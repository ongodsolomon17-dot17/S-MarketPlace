"""Phone verification by text message. The provider is chosen with SMS_PROVIDER on Render (see sms_service.py).

The code is only ever sent to the number saved on the signed-in account. Codes are stored hashed, expire, allow a few tries and
are rate-limited per person, per phone number and for the whole platform (so nobody can run up the SMS bill). A verified number
belongs to one account only. Changing the number clears the verification.
"""
import re

import psycopg
from flask import Blueprint, g, jsonify

import config
import security_service as sec
import sms_service
from auth import USER_COLUMNS, public_user, require_login
from database import db
from helpers import TOO_MANY_MESSAGE, json_body, too_many_requests

bp = Blueprint('phone_verify', __name__)
COOLDOWN_SECONDS = 60
PER_USER_HOUR = 5
PER_PHONE_DAY = 5
NEEDED = 'Verify your phone number first (Settings → Security → Verify my phone).'


def required_for(user):
    """True when SMS is on, the rule is on, and this person has not verified their number yet."""
    return bool(config.SMS_VERIFY_REQUIRED and sms_service.enabled() and not user.get('phone_verified_at'))


def gate(user):
    """None when fine, else a (response, status) that tells the app to open the verify screen."""
    if required_for(user):
        return jsonify(error=NEEDED, phone_required=True), 403
    return None


def _row(con, user_id):
    return con.execute('SELECT phone, phone_verified_at FROM users WHERE id=%s', (user_id,)).fetchone()


@bp.get('/api/phone/status')
@require_login
def phone_status():
    with db() as con:
        row = _row(con, g.user['id'])
        wait = con.execute("SELECT GREATEST(0, %s - EXTRACT(EPOCH FROM (NOW() - MAX(created_at)))) AS s FROM sms_sends WHERE user_id=%s",
                           (COOLDOWN_SECONDS, g.user['id'])).fetchone()['s']
    return jsonify(enabled=sms_service.enabled(), required=bool(config.SMS_VERIFY_REQUIRED and sms_service.enabled()),
                   verified=bool(row['phone_verified_at']), phone=sms_service.mask(row['phone']) if row['phone'] else '',
                   has_phone=sms_service.valid_phone(row['phone']), resend_in=int(wait or 0))


@bp.post('/api/phone/send')
@require_login
def send_code():
    if too_many_requests('phone-send', 8, 900):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    if not sms_service.enabled():
        return jsonify(error='Phone verification is not switched on yet.'), 503
    uid = g.user['id']
    with db() as con:
        con.execute('SELECT id FROM users WHERE id=%s FOR UPDATE', (uid,))              # one request at a time per person
        row = _row(con, uid)
        phone = row['phone']
        if row['phone_verified_at']:
            return jsonify(message='Your phone is already verified.', verified=True)
        if not sms_service.valid_phone(phone):
            return jsonify(error='Add a valid phone number first (Settings → Profile), then verify it.', need_phone=True), 400
        if con.execute('SELECT 1 FROM users WHERE phone=%s AND phone_verified_at IS NOT NULL AND id<>%s', (phone, uid)).fetchone():
            return jsonify(error='That phone number is already verified on another account.'), 409
        last = con.execute("SELECT EXTRACT(EPOCH FROM (NOW() - MAX(created_at))) AS s FROM sms_sends WHERE user_id=%s", (uid,)).fetchone()['s']
        if last is not None and last < COOLDOWN_SECONDS:
            wait = int(COOLDOWN_SECONDS - last) + 1
            return jsonify(error=f'Please wait {wait} seconds before asking for another code.', resend_in=wait), 429
        if con.execute("SELECT COUNT(*) AS n FROM sms_sends WHERE user_id=%s AND created_at > NOW() - INTERVAL '1 hour'", (uid,)).fetchone()['n'] >= PER_USER_HOUR:
            return jsonify(error='Too many codes requested. Try again in an hour.'), 429
        if con.execute("SELECT COUNT(*) AS n FROM sms_sends WHERE phone=%s AND created_at > NOW() - INTERVAL '1 day'", (phone,)).fetchone()['n'] >= PER_PHONE_DAY:
            return jsonify(error='Too many codes were sent to this number today. Try again tomorrow.'), 429
        if con.execute("SELECT COUNT(*) AS n FROM sms_sends WHERE created_at > NOW() - INTERVAL '1 day'").fetchone()['n'] >= config.SMS_DAILY_LIMIT:
            return jsonify(error='Text messages are paused for today. Please try again tomorrow or contact support.'), 503
        if sms_service.provider_kind() == 'verify':
            sent = sms_service.verify_start(phone)
        else:
            code = sec.new_code(con, uid, 'phone', new_phone=phone)
            sent = sms_service.send_text(phone, f'STECH MART code: {code}. It works for {sec.CODE_MINUTES} minutes. Never share it with anyone.')
        con.execute('INSERT INTO sms_sends(user_id, phone, provider, ok) VALUES(%s,%s,%s,%s)', (uid, phone, sms_service.provider_name(), sent))
        if sent:
            sec.log_event(con, uid, 'phone_code_sent')
    if not sent:
        return jsonify(error='We could not send the text right now. Please try again in a minute.'), 502
    return jsonify(message=f'We sent a 6-digit code to {sms_service.mask(phone)}.', phone=sms_service.mask(phone), resend_in=COOLDOWN_SECONDS)


@bp.post('/api/phone/verify')
@require_login
def verify_code():
    if too_many_requests('phone-verify', 10, 900):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    if not sms_service.enabled():
        return jsonify(error='Phone verification is not switched on yet.'), 503
    code = str(json_body().get('code', '')).strip()
    bad = jsonify(error='That code is wrong or has expired.'), 400
    if not re.fullmatch(r'\d{6}', code):
        return bad
    uid = g.user['id']
    with db() as con:
        con.execute('SELECT id FROM users WHERE id=%s FOR UPDATE', (uid,))
        row = _row(con, uid)
        if row['phone_verified_at']:
            return jsonify(message='Your phone is already verified.', user=public_user(con.execute(f'SELECT {USER_COLUMNS} FROM users WHERE id=%s', (uid,)).fetchone()))
        phone = row['phone']
        if not sms_service.valid_phone(phone):
            return bad
        if sms_service.provider_kind() == 'verify':
            # the company counts the tries; ours is an extra per-person cap on the checks
            if con.execute("SELECT COUNT(*) AS n FROM sms_sends WHERE user_id=%s AND ok AND created_at > NOW() - INTERVAL '10 minutes'", (uid,)).fetchone()['n'] == 0:
                return bad                                    # no code was requested lately
            if not sms_service.verify_check(phone, code):
                return bad
        else:
            hit = sec.use_code(con, uid, 'phone', code)
            if not hit or hit['new_phone'] != phone:          # the number was changed after the code was sent
                return bad
        try:
            updated = con.execute(f'UPDATE users SET phone_verified_at=NOW() WHERE id=%s AND phone=%s RETURNING {USER_COLUMNS}', (uid, phone)).fetchone()
        except psycopg.errors.UniqueViolation:
            return jsonify(error='That phone number is already verified on another account.'), 409
        if not updated:
            return bad
        sec.log_event(con, uid, 'phone_verified')
    return jsonify(message='Phone verified.', user=public_user(updated))
