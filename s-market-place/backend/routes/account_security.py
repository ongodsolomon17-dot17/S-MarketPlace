"""Account security for everyone: the "where you're signed in" list and optional two-step sign-in (authenticator app)."""
import hashlib
import re
import secrets

from flask import Blueprint, g, jsonify
from itsdangerous import BadSignature, SignatureExpired
from werkzeug.security import check_password_hash

import config
import staff_service
import escrow_service
import mfa_service
import security_service as sec
from auth import (USER_COLUMNS, _fingerprint, make_admin_mfa_challenge, make_token, public_user, read_admin_mfa_challenge,
                  require_login)
from database import db
from helpers import TOO_MANY_MESSAGE, iso, json_body, too_many_requests

bp = Blueprint('account_security', __name__)
MFA_LOGIN_PATH = '/api/auth/mfa/login'


def _too_many():
    return jsonify(error=TOO_MANY_MESSAGE), 429


def mfa_available():
    return bool(config.MFA_ENCRYPTION_KEY)


def user_has_mfa(con, user_id):
    return bool(con.execute('SELECT 1 FROM user_mfa WHERE user_id=%s AND enabled_at IS NOT NULL', (user_id,)).fetchone())


def start_mfa_challenge(user_row):
    """The answer to a correct password when the account has two-step sign-in turned on."""
    return dict(message='Enter the code from your authenticator app.', mfa_required=True, mfa_endpoint=MFA_LOGIN_PATH,
                challenge=make_admin_mfa_challenge(user_row['id'], user_row['password_hash']))


def _mask_ip(ip):
    if '.' in ip:
        parts = ip.split('.')
        return '.'.join(parts[:2] + ['x', 'x']) if len(parts) == 4 else ip
    return ip.split(':')[0] + ':…' if ip else ''


# ----------------------------------------------------------------------------- where you're signed in
@bp.get('/api/account/sessions')
@require_login
def list_sessions():
    with db() as con:
        rows = con.execute("""SELECT id, sid, device_label, ip, created_at, last_seen FROM user_sessions
                              WHERE user_id=%s AND revoked_at IS NULL ORDER BY last_seen DESC LIMIT 30""", (g.user['id'],)).fetchall()
    current = g.user.get('_sid')
    return jsonify(sessions=[dict(id=r['id'], device=r['device_label'] or 'Unknown device', ip=_mask_ip(r['ip']), signed_in=iso(r['created_at']),
                                  last_seen=iso(r['last_seen']), current=bool(current and r['sid'] == current)) for r in rows])


@bp.delete('/api/account/sessions/<int:session_id>')
@require_login
def sign_out_session(session_id):
    with db() as con:
        row = con.execute('UPDATE user_sessions SET revoked_at=NOW() WHERE id=%s AND user_id=%s AND revoked_at IS NULL RETURNING sid',
                          (session_id, g.user['id'])).fetchone()
        if row:
            sec.log_event(con, g.user['id'], 'session_ended')
    if not row:
        return jsonify(error='That device is already signed out.'), 404
    return jsonify(message='That device has been signed out.', was_current=bool(g.user.get('_sid') and row['sid'] == g.user['_sid']))


# ----------------------------------------------------------------------------- two-step sign-in (optional)
@bp.get('/api/account/mfa')
@require_login
def mfa_status():
    with db() as con:
        enabled = user_has_mfa(con, g.user['id'])
        left = con.execute('SELECT COUNT(*)::int AS n FROM user_mfa_recovery_codes WHERE user_id=%s AND used_at IS NULL', (g.user['id'],)).fetchone()['n'] if enabled else 0
    return jsonify(available=mfa_available() and not g.user['is_admin'], enabled=enabled, recovery_left=left)


def _password_ok(con, password):
    row = con.execute('SELECT password_hash FROM users WHERE id=%s', (g.user['id'],)).fetchone()
    return bool(row) and check_password_hash(row['password_hash'], str(password or ''))


def _code_ok(con, user_id, code, recovery):
    """True when a current authenticator code (or an unused recovery code) is right. Uses it up so it cannot be replayed."""
    row = con.execute('SELECT secret_encrypted FROM user_mfa WHERE user_id=%s AND enabled_at IS NOT NULL', (user_id,)).fetchone()
    if not row:
        return False
    if code:
        step = mfa_service.matching_totp_step(mfa_service.decrypt_secret(row['secret_encrypted']), code)
        if step is None:
            return False
        return bool(con.execute('UPDATE user_mfa SET last_used_step=%s WHERE user_id=%s AND last_used_step < %s RETURNING user_id',
                                (step, user_id, step)).fetchone())
    recovery = str(recovery or '').strip().upper()
    if not re.fullmatch(r'[A-F0-9]{16}', recovery):
        return False
    return bool(con.execute('UPDATE user_mfa_recovery_codes SET used_at=NOW() WHERE user_id=%s AND code_hash=%s AND used_at IS NULL RETURNING id',
                            (user_id, hashlib.sha256(recovery.encode('ascii')).hexdigest())).fetchone())


@bp.post('/api/account/mfa/start')
@require_login
def mfa_start():
    if not mfa_available() or g.user['is_admin']:
        return jsonify(error='Two-step sign-in is not available for this account.'), 400
    if too_many_requests('mfa-start', 10, 3600):
        return _too_many()
    data = json_body()
    with db() as con:
        if not _password_ok(con, data.get('password')):
            return jsonify(error='Your password is incorrect.'), 400
        if user_has_mfa(con, g.user['id']):
            return jsonify(error='Two-step sign-in is already on.'), 409
        secret = mfa_service.new_totp_secret()
        con.execute("""INSERT INTO user_mfa(user_id, secret_encrypted, enabled_at, last_used_step) VALUES(%s,%s,NULL,0)
                       ON CONFLICT (user_id) DO UPDATE SET secret_encrypted=EXCLUDED.secret_encrypted, enabled_at=NULL, last_used_step=0""",
                    (g.user['id'], mfa_service.encrypt_secret(secret)))
    return jsonify(secret=secret, uri=mfa_service.provisioning_uri(secret, g.user['email']),
                   message='Add this key to your authenticator app, then enter the 6-digit code it shows.')


@bp.post('/api/account/mfa/enable')
@require_login
def mfa_enable():
    if too_many_requests('mfa-enable', 10, 900):
        return _too_many()
    code = str(json_body().get('code', '')).strip()
    with db() as con:
        row = con.execute('SELECT secret_encrypted FROM user_mfa WHERE user_id=%s AND enabled_at IS NULL', (g.user['id'],)).fetchone()
        if not row:
            return jsonify(error='Start the setup first.'), 400
        step = mfa_service.matching_totp_step(mfa_service.decrypt_secret(row['secret_encrypted']), code)
        if step is None:
            return jsonify(error='That code is not right. Check the time on your phone and try the newest code.'), 400
        con.execute('UPDATE user_mfa SET enabled_at=NOW(), last_used_step=%s WHERE user_id=%s', (step, g.user['id']))
        con.execute('DELETE FROM user_mfa_recovery_codes WHERE user_id=%s', (g.user['id'],))
        codes = [secrets.token_hex(8).upper() for _ in range(10)]
        for c in codes:
            con.execute('INSERT INTO user_mfa_recovery_codes(user_id, code_hash) VALUES(%s,%s)', (g.user['id'], hashlib.sha256(c.encode('ascii')).hexdigest()))
        sec.log_event(con, g.user['id'], 'mfa_enabled')
        escrow_service.notify(con, g.user['id'], 'Two-step sign-in is on', 'Your account now asks for an authenticator code at sign-in.', 'settings')
    return jsonify(message='Two-step sign-in is on. Save these recovery codes somewhere private. Each one works once.', recovery_codes=codes)


@bp.post('/api/account/mfa/disable')
@require_login
def mfa_disable():
    if too_many_requests('mfa-disable', 10, 900):
        return _too_many()
    data = json_body()
    with db() as con:
        if not _password_ok(con, data.get('password')):
            return jsonify(error='Your password is incorrect.'), 400
        if not _code_ok(con, g.user['id'], str(data.get('code', '')).strip(), data.get('recovery_code')):
            return jsonify(error='Enter a current authenticator code or an unused recovery code.'), 400
        con.execute('DELETE FROM user_mfa WHERE user_id=%s', (g.user['id'],))
        con.execute('DELETE FROM user_mfa_recovery_codes WHERE user_id=%s', (g.user['id'],))
        sec.log_event(con, g.user['id'], 'mfa_disabled')
        escrow_service.notify(con, g.user['id'], 'Two-step sign-in was turned off', 'If this was not you, change your password now.', 'settings')
    return jsonify(message='Two-step sign-in is off.')


@bp.post(MFA_LOGIN_PATH)
def mfa_login():
    data = json_body()
    challenge = str(data.get('challenge', '')).strip()
    code, recovery = str(data.get('code', '')).strip(), data.get('recovery_code')
    if not challenge or not (code or recovery):
        return jsonify(error='Enter the code from your authenticator app.'), 400
    if too_many_requests(f'user-mfa-login:{challenge[:32]}', 10, 300):
        return _too_many()
    try:
        payload = read_admin_mfa_challenge(challenge)
    except (BadSignature, SignatureExpired, TypeError, ValueError):
        return jsonify(error='Your sign-in expired. Sign in again.'), 401
    if not isinstance(payload, list) or len(payload) != 2 or not isinstance(payload[0], int):
        return jsonify(error='Your sign-in is invalid. Sign in again.'), 401
    user_id = payload[0]
    if too_many_requests(f'user-mfa-account:{user_id}', 15, 900):
        return _too_many()
    with db() as con:
        user = con.execute(f'SELECT {USER_COLUMNS},password_hash FROM users WHERE id=%s', (user_id,)).fetchone()
        if not user or _fingerprint(user['password_hash']) != str(payload[1]) or staff_service.is_admin_id(user_id):
            return jsonify(error='Your sign-in is invalid. Sign in again.'), 401
        if not _code_ok(con, user_id, code, recovery):
            sec.log_event(con, user_id, 'mfa_failed')
            return jsonify(error='That code is wrong, expired or already used.'), 401
        sec.note_login(con, user)
    return jsonify(message='You are now signed in.', user=public_user(user), token=make_token(user_id, user['password_hash']))
