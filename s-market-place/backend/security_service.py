"""Account security helpers: one-time codes, the security log and new-login alerts."""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from flask import request

import config
import email_service
import escrow_service

CODE_MINUTES = 15
MAX_CODE_TRIES = 5
LOGIN_FAILS_BEFORE_LOCK = 5
LOCK_MINUTES = 15


def _now():
    return datetime.now(timezone.utc)


def _hash_code(user_id, purpose, code):
    return hmac.new(config.SECRET_KEY.encode(), f'{user_id}:{purpose}:{code}'.encode(), hashlib.sha256).hexdigest()


def new_code(con, user_id, purpose, new_email=None, new_phone=None):
    """Make a fresh 6-digit code (older unused ones of the same kind stop working) and return it."""
    code = f'{secrets.randbelow(1000000):06d}'
    con.execute('UPDATE security_codes SET used_at=NOW() WHERE user_id=%s AND purpose=%s AND used_at IS NULL', (user_id, purpose))
    con.execute('INSERT INTO security_codes(user_id, purpose, code_hash, new_email, new_phone, expires_at) VALUES(%s,%s,%s,%s,%s,%s)',
                (user_id, purpose, _hash_code(user_id, purpose, code), new_email, new_phone, _now() + timedelta(minutes=CODE_MINUTES)))
    return code


def use_code(con, user_id, purpose, code):
    """Check a code. Returns the code row when right (and marks it used), otherwise None. Wrong tries are counted."""
    row = con.execute('SELECT * FROM security_codes WHERE user_id=%s AND purpose=%s AND used_at IS NULL ORDER BY id DESC LIMIT 1 FOR UPDATE',
                      (user_id, purpose)).fetchone()
    if not row or row['expires_at'] < _now() or row['attempts'] >= MAX_CODE_TRIES:
        return None
    if not hmac.compare_digest(row['code_hash'], _hash_code(user_id, purpose, str(code).strip())):
        con.execute('UPDATE security_codes SET attempts = attempts + 1 WHERE id=%s', (row['id'],))
        return None
    con.execute('UPDATE security_codes SET used_at=NOW() WHERE id=%s', (row['id'],))
    return row


def _device():
    """A short fingerprint of this browser + network, and a friendly label for the security log."""
    agent = request.headers.get('User-Agent', '')[:300]
    ip = request.remote_addr or ''
    fingerprint = hashlib.sha256(f'{agent}|{ip}'.encode()).hexdigest()[:32]
    low = agent.lower()
    system = next((name for key, name in (('android', 'Android'), ('iphone', 'iPhone'), ('ipad', 'iPad'), ('windows', 'Windows'),
                                          ('mac os', 'Mac'), ('linux', 'Linux')) if key in low), 'Unknown device')
    browser = next((name for key, name in (('edg/', 'Edge'), ('opr/', 'Opera'), ('chrome', 'Chrome'), ('firefox', 'Firefox'),
                                           ('safari', 'Safari')) if key in low), 'browser')
    return ip[:60], fingerprint, f'{browser} on {system}'


def log_event(con, user_id, event, detail=''):
    ip, fingerprint, label = _device()
    con.execute('INSERT INTO security_log(user_id, event, detail, ip, device, device_label) VALUES(%s,%s,%s,%s,%s,%s)',
                (user_id, event, detail[:200], ip, fingerprint, label))


def note_login(con, user):
    """Record a successful sign-in. If this device has never signed in to the account before, warn the owner."""
    ip, fingerprint, label = _device()
    seen = con.execute("SELECT 1 FROM security_log WHERE user_id=%s AND event='login' AND device=%s LIMIT 1",
                       (user['id'], fingerprint)).fetchone()
    had_logins = con.execute("SELECT 1 FROM security_log WHERE user_id=%s AND event='login' LIMIT 1", (user['id'],)).fetchone()
    log_event(con, user['id'], 'login')
    if not seen and had_logins:               # the very first sign-in after sign-up is not a surprise
        escrow_service.notify(con, user['id'], 'New sign-in to your account',
                              f'{label}. If this was not you, change your password and use "Log out of all devices".', 'settings')
        email_service.send_email(user['email'], 'New sign-in to your STECH MART account',
                                 f"Hi {user.get('first_name') or ''},\n\nYour account was just signed in to from {label}.\n"
                                 'If this was you, there is nothing to do. If not, change your password right away and use '
                                 '"Log out of all devices" in Settings.')


def lock_remaining(row):
    """Minutes left on an account lock, or 0."""
    until = row.get('locked_until')
    if until and until > _now():
        return max(1, int((until - _now()).total_seconds() // 60) + 1)
    return 0
