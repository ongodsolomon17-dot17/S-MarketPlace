"""Public settings for the sign-in page (Turnstile + Google) and "Continue with Google".
Everything here is OFF until the matching environment variables are set on Render."""
import re
import secrets

import psycopg
import requests
from flask import Blueprint, jsonify, request
from werkzeug.security import generate_password_hash

import config
import staff_service
import security_service as sec
from auth import USER_COLUMNS, make_token, public_user
from cloudflare import check_turnstile
from database import db
from helpers import TOO_MANY_MESSAGE, json_body, too_many_requests

bp = Blueprint('external_auth', __name__)
TOKENINFO_URL = 'https://oauth2.googleapis.com/tokeninfo'
GOOGLE_ISSUERS = {'accounts.google.com', 'https://accounts.google.com'}


@bp.get('/api/public-config')
def public_config():
    """What the sign-in page needs to know. Only public values: the site key and the Google client id are meant to be seen."""
    return jsonify(turnstile_site_key=config.TURNSTILE_SITE_KEY if config.TURNSTILE_ENABLED else '',
                   google_client_id=config.GOOGLE_CLIENT_ID)


def _google_profile(credential):
    """Check a Google sign-in token with Google and return its profile, or None. (Separate function so tests can replace it.)"""
    reply = requests.get(TOKENINFO_URL, params={'id_token': credential}, timeout=8)
    if reply.status_code != 200:
        return None
    info = reply.json()
    if info.get('aud') != config.GOOGLE_CLIENT_ID or info.get('iss') not in GOOGLE_ISSUERS:
        return None
    if str(info.get('email_verified')).lower() != 'true' or not info.get('email') or not info.get('sub'):
        return None
    return info


def _free_username(con, email):
    base = re.sub(r'[^A-Za-z0-9_.-]', '', email.split('@')[0])[:20] or 'user'
    if len(base) < 3:
        base = (base + 'user')[:20]
    for _ in range(20):
        name = f'{base}{secrets.randbelow(9000) + 1000}'
        if not con.execute('SELECT 1 FROM users WHERE LOWER(username)=LOWER(%s)', (name,)).fetchone():
            return name
    return f'{base}{secrets.token_hex(3)}'


@bp.post('/api/auth/google')
def google_sign_in():
    """Sign in (or sign up) with a Google account.
    First call: {credential}. A brand-new person gets {needs_profile: true} and sends again with {role, store_name?}."""
    if not config.GOOGLE_CLIENT_ID:
        return jsonify(error='Sign in with Google is not switched on.'), 404
    if too_many_requests('google-auth', 20, 600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    data = json_body()
    credential = str(data.get('credential') or '').strip()
    if not credential or len(credential) > 4096:
        return jsonify(error='Google sign-in did not complete. Please try again.'), 400
    try:
        info = _google_profile(credential)
    except (requests.RequestException, ValueError):
        return jsonify(error='Google could not be reached. Please try again in a moment.'), 503
    if not info:
        return jsonify(error='Google sign-in could not be verified. Please try again.'), 401
    sub, email = str(info['sub']), str(info['email']).strip().lower()
    first = str(info.get('given_name') or '').strip()[:80]
    last = str(info.get('family_name') or '').strip()[:80]
    if not first:
        first = (str(info.get('name') or '').split(' ')[0] or email.split('@')[0])[:80]
    if not last:
        last = '.'

    with db() as con:
        row = con.execute(f'SELECT * FROM users WHERE google_sub=%s', (sub,)).fetchone()
        if not row:
            row = con.execute('SELECT * FROM users WHERE LOWER(email)=%s', (email,)).fetchone()
            if row:
                if staff_service.is_admin_id(row['id']):
                    return jsonify(error='Admin accounts must sign in with their password and authenticator code.'), 403
                # Google has proven this person owns the email. If it was never verified here, someone else may have
                # registered it first, so their password is thrown away and every old sign-in stops working.
                if not row['email_verified_at']:
                    con.execute('UPDATE users SET password_hash=%s, token_version=token_version+1 WHERE id=%s',
                                (generate_password_hash(secrets.token_urlsafe(32)), row['id']))
                    from auth import revoke_all_sessions
                    revoke_all_sessions(con, row['id'])
                con.execute('UPDATE users SET google_sub=%s, email_verified_at=COALESCE(email_verified_at, NOW()) WHERE id=%s', (sub, row['id']))
                sec.log_event(con, row['id'], 'login', 'google linked')
                row = con.execute('SELECT * FROM users WHERE id=%s', (row['id'],)).fetchone()
        if row and staff_service.is_admin_id(row['id']):
            return jsonify(error='Admin accounts must sign in with their password and authenticator code.'), 403

        if not row:                                                     # new person
            role = str(data.get('role') or '').lower()
            if role not in config.ROLES:
                return jsonify(needs_profile=True, email=email, first_name=first, last_name=last,
                               message='Almost done: are you here to buy or to sell?')
            store = str(data.get('store_name') or '').strip()[:120] if role == 'trader' else ''
            if role == 'trader' and not store:
                return jsonify(error='Enter your shop name to create a trader account.', needs_profile=True), 400
            try:
                row = con.execute(
                    f'INSERT INTO users(role,first_name,last_name,username,email,phone,password_hash,store_name,google_sub,email_verified_at) '
                    f'VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW()) RETURNING *',
                    (role, first, last, _free_username(con, email), email, '', generate_password_hash(secrets.token_urlsafe(32)), store, sub)).fetchone()
            except psycopg.errors.UniqueViolation:
                return jsonify(error='That account already exists. Please try again.'), 409
            if role == 'trader':
                con.execute('INSERT INTO trader_subscriptions(trader_id) VALUES(%s) ON CONFLICT (trader_id) DO NOTHING', (row['id'],))
            con.execute('UPDATE users SET onboarding_pending = TRUE WHERE id = %s', (row['id'],))
            sec.log_event(con, row['id'], 'login', 'account created with google')

        wait = sec.lock_remaining(row)
        if wait:
            return jsonify(error=f'This account is locked for {wait} more minute{"" if wait == 1 else "s"}.', locked=True), 429
        has_mfa = con.execute('SELECT 1 FROM user_mfa WHERE user_id=%s AND enabled_at IS NOT NULL', (row['id'],)).fetchone()

    if has_mfa:                                                         # two-step sign-in still applies to Google sign-ins
        from routes.account_security import start_mfa_challenge
        return jsonify(start_mfa_challenge(row))
    with db() as con:
        sec.note_login(con, row)
        user = con.execute(f'SELECT {USER_COLUMNS} FROM users WHERE id=%s', (row['id'],)).fetchone()
    return jsonify(message='You are now signed in.', user=public_user(user), token=make_token(row['id'], row['password_hash']))
