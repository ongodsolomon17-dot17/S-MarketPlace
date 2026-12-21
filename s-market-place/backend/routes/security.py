"""Account security: forgot password, email verification and change, "log out of all devices", the security log."""
import re

import psycopg
from flask import Blueprint, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

import config
from cloudflare import check_turnstile
import email_service
import security_service as sec
from auth import make_token, public_user, require_admin, require_login, revoke_all_sessions, USER_COLUMNS
from database import db
from helpers import TOO_MANY_MESSAGE, iso, json_body, too_many_requests

bp = Blueprint('security', __name__)
EMAIL_PATTERN = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def _too_many():
    return jsonify(error=TOO_MANY_MESSAGE), 429


# ----------------------------------------------------------------------------- forgot password
@bp.post('/api/password/forgot')
def forgot_password():
    """Email a 6-digit code. The answer is the same whether or not the email has an account (so it cannot be used to find accounts)."""
    if too_many_requests('forgot', 5, 900):
        return _too_many()
    data = json_body()
    human = check_turnstile(data, request.remote_addr)
    if human:
        return jsonify(error=human[0], captcha=True), human[1]
    email = str(data.get('email', '')).strip().lower()
    reply = jsonify(message='If that email has an account, a 6-digit code is on its way. It works for 15 minutes.')
    if not EMAIL_PATTERN.match(email) or len(email) > 255:
        return reply
    with db() as con:
        user = con.execute('SELECT id, first_name, email FROM users WHERE LOWER(email)=%s', (email,)).fetchone()
        if not user or too_many_requests(f'forgot:{user["id"]}', 3, 900):
            return reply
        code = sec.new_code(con, user['id'], 'reset')
        sec.log_event(con, user['id'], 'reset_requested')
    email_service.send_email(user['email'], 'Your STECH MART password reset code',
                             f"Hi {user['first_name']},\n\nYour password reset code is {code}. It works for {sec.CODE_MINUTES} minutes.\n"
                             'If you did not ask for this, ignore this email: your password has not changed.')
    return reply


@bp.post('/api/password/reset')
def reset_password():
    if too_many_requests('reset', 10, 900):
        return _too_many()
    data = json_body()
    email, code, new = str(data.get('email', '')).strip().lower(), str(data.get('code', '')).strip(), str(data.get('new_password', ''))
    if not 8 <= len(new) <= 128:
        return jsonify(error='The new password must be between 8 and 128 characters.'), 400
    bad = jsonify(error='That code is wrong or has expired. Ask for a new one.')
    with db() as con:
        user = con.execute('SELECT id FROM users WHERE LOWER(email)=%s', (email,)).fetchone()
        if not user or not re.fullmatch(r'\d{6}', code) or not sec.use_code(con, user['id'], 'reset', code):
            return bad, 400
        con.execute('UPDATE users SET password_hash=%s, token_version=token_version+1, failed_logins=0, locked_until=NULL, '
                    'email_verified_at=COALESCE(email_verified_at, NOW()) WHERE id=%s',      # the code reached their inbox
                    (generate_password_hash(new), user['id']))
        revoke_all_sessions(con, user['id'])
        sec.log_event(con, user['id'], 'password_reset')
        import escrow_service
        escrow_service.notify(con, user['id'], 'Your password was reset',
                              'All devices were signed out. If this was not you, contact support at once.', 'settings')
    return jsonify(message='Password changed. Sign in with your new password.')


# ----------------------------------------------------------------------------- email: verify and change
def _need_email():
    return jsonify(error='Email sending is not set up on this server yet, so codes cannot be sent. Please contact support.'), 503


@bp.post('/api/email/verify/send')
@require_login
def send_verify_code():
    if too_many_requests('verify-send', 5, 900):
        return _too_many()
    if g.user.get('email_verified_at'):
        return jsonify(message='Your email is already verified.')
    if not email_service.email_ready():
        return _need_email()
    with db() as con:
        code = sec.new_code(con, g.user['id'], 'verify')
    email_service.send_email(g.user['email'], 'Verify your STECH MART email', f'Your verification code is {code}. It works for {sec.CODE_MINUTES} minutes.')
    return jsonify(message=f"We sent a 6-digit code to {g.user['email']}.")


@bp.post('/api/email/verify')
@require_login
def verify_email():
    if too_many_requests('verify', 10, 900):
        return _too_many()
    code = str(json_body().get('code', '')).strip()
    with db() as con:
        if not re.fullmatch(r'\d{6}', code) or not sec.use_code(con, g.user['id'], 'verify', code):
            return jsonify(error='That code is wrong or has expired.'), 400
        row = con.execute(f'UPDATE users SET email_verified_at=NOW() WHERE id=%s RETURNING {USER_COLUMNS}', (g.user['id'],)).fetchone()
        sec.log_event(con, g.user['id'], 'email_verified')
    return jsonify(message='Email verified.', user=public_user(row))


def start_email_change(con, user, new_email, password):
    """Called by the profile editor. Returns (error_response_or_None). The email only changes after the code is confirmed."""
    if too_many_requests('email-change', 5, 900):
        return _too_many()
    row = con.execute('SELECT password_hash FROM users WHERE id=%s', (user['id'],)).fetchone()
    if not password:
        return jsonify(error='Enter your password to change your email.', password_required=True), 403
    if not check_password_hash(row['password_hash'], password):
        sec.log_event(con, user['id'], 'email_change_bad_password')
        return jsonify(error='Your password is incorrect.', password_required=True), 403
    if con.execute('SELECT 1 FROM users WHERE LOWER(email)=%s', (new_email,)).fetchone():
        return jsonify(error='That email is already in use.'), 409
    if not email_service.email_ready():
        return _need_email()
    code = sec.new_code(con, user['id'], 'email_change', new_email)
    email_service.send_email(new_email, 'Confirm your new STECH MART email',
                             f'Your code is {code}. It works for {sec.CODE_MINUTES} minutes. Enter it in Settings to finish changing your email.')
    sec.log_event(con, user['id'], 'email_change_requested', new_email)
    return None


@bp.post('/api/email/change/confirm')
@require_login
def confirm_email_change():
    if too_many_requests('email-confirm', 10, 900):
        return _too_many()
    code = str(json_body().get('code', '')).strip()
    try:
        with db() as con:
            old = con.execute('SELECT email FROM users WHERE id=%s', (g.user['id'],)).fetchone()['email']
            used = sec.use_code(con, g.user['id'], 'email_change', code) if re.fullmatch(r'\d{6}', code) else None
            if not used:
                return jsonify(error='That code is wrong or has expired.'), 400
            row = con.execute(f'UPDATE users SET email=%s, email_verified_at=NOW() WHERE id=%s RETURNING {USER_COLUMNS}',
                              (used['new_email'], g.user['id'])).fetchone()
            sec.log_event(con, g.user['id'], 'email_changed', used['new_email'])
    except psycopg.errors.UniqueViolation:
        return jsonify(error='That email is already in use.'), 409
    email_service.send_email(old, 'Your STECH MART email was changed',
                             f'The email on your account was changed to {used["new_email"]}. If this was not you, contact support right away.')
    return jsonify(message='Email changed and verified.', user=public_user(row))


# ----------------------------------------------------------------------------- sign out everywhere, security log
@bp.post('/api/logout-all')
@require_login
def logout_all_devices():
    """Every token issued so far stops working, including this one; the answer carries a fresh token for this device."""
    with db() as con:
        row = con.execute('UPDATE users SET token_version=token_version+1 WHERE id=%s RETURNING password_hash', (g.user['id'],)).fetchone()
        revoke_all_sessions(con, g.user['id'])
        sec.log_event(con, g.user['id'], 'logout_all')
    return jsonify(message='Every other device has been signed out.',
                   token=make_token(g.user['id'], row['password_hash'], admin_mfa_verified=bool(g.user.get('_admin_mfa_verified'))))


EVENT_LABEL = {'login': 'Signed in', 'login_failed': 'Wrong password', 'locked': 'Account locked after wrong passwords',
               'password_changed': 'Password changed', 'password_reset': 'Password reset', 'reset_requested': 'Password reset asked for',
               'logout_all': 'Logged out of all devices', 'email_changed': 'Email changed', 'email_change_requested': 'Email change asked for',
               'email_change_bad_password': 'Wrong password while changing email', 'email_verified': 'Email verified', 'phone_code_sent': 'Phone code sent', 'phone_verified': 'Phone verified',
               'pin_failed': 'Wrong PIN', 'admin_login': 'Admin signed in', 'admin_mfa_failed': 'Wrong authenticator code'}


@bp.get('/api/security/log')
@require_login
def my_security_log():
    with db() as con:
        rows = con.execute('SELECT event, detail, ip, device_label, created_at FROM security_log WHERE user_id=%s ORDER BY id DESC LIMIT 30',
                           (g.user['id'],)).fetchall()
    return jsonify(events=[{'event': r['event'], 'label': EVENT_LABEL.get(r['event'], r['event']), 'detail': r['detail'],
                            'device': r['device_label'], 'created_at': iso(r['created_at'])} for r in rows],
                   email_verified=bool(g.user.get('email_verified_at')))


@bp.get('/api/admin/security')
@require_admin
def admin_security():
    """Admin Security tab: recent security events across the marketplace, with paging, and who is locked out right now."""
    page = max(1, int(request.args.get('page', 1) or 1)) if str(request.args.get('page', '1')).isdigit() else 1
    kind = request.args.get('kind', '')
    where, args = '', []
    if kind == 'failures':
        where = "WHERE l.event IN ('login_failed','locked','admin_mfa_failed','pin_failed','email_change_bad_password')"
    elif kind == 'changes':
        where = "WHERE l.event IN ('password_changed','password_reset','email_changed','logout_all')"
    with db() as con:
        rows = con.execute(f"""SELECT l.event, l.detail, l.ip, l.device_label, l.created_at, u.username, u.email
                               FROM security_log l LEFT JOIN users u ON u.id = l.user_id {where}
                               ORDER BY l.id DESC LIMIT 26 OFFSET %s""", (*args, (page - 1) * 25)).fetchall()
        locked = con.execute('SELECT id, username, email, locked_until FROM users WHERE locked_until > NOW() ORDER BY locked_until DESC LIMIT 50').fetchall()
    return jsonify(events=[{'event': r['event'], 'label': EVENT_LABEL.get(r['event'], r['event']), 'detail': r['detail'], 'ip': r['ip'],
                            'device': r['device_label'], 'username': r['username'], 'created_at': iso(r['created_at'])} for r in rows[:25]],
                   has_more=len(rows) > 25, page=page,
                   locked=[{'id': r['id'], 'username': r['username'], 'email': r['email'], 'locked_until': iso(r['locked_until'])} for r in locked])


@bp.post('/api/admin/security/unlock/<int:user_id>')
@require_admin
def admin_unlock(user_id):
    with db() as con:
        con.execute('UPDATE users SET failed_logins=0, locked_until=NULL WHERE id=%s', (user_id,))
    return jsonify(message='Account unlocked.')
