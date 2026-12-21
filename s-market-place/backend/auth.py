"""Who is making this request? Signed login tokens, role checks, and the guest "visitor id"."""
import hashlib
import hmac
import re
import secrets
from datetime import datetime
from decimal import Decimal
from functools import wraps

from flask import g, has_request_context, jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

import config
from database import db

# Columns of the users table that are safe to send to the browser (never the password hash).
USER_COLUMNS = 'id,role,first_name,last_name,username,email,phone,store_name,store_description,profile_image,bio,banner_image,is_verified,created_at,email_verified_at,shop_hashtags,suspended_at,suspend_reason,country,phone_verified_at'

serializer = URLSafeTimedSerializer(config.SECRET_KEY, salt='smp-auth-v1')
admin_mfa_challenge_serializer = URLSafeTimedSerializer(
    config.SECRET_KEY,
    salt='smp-admin-mfa-challenge-v1'
)
VISITOR_ID_PATTERN = re.compile(r'[A-Za-z0-9_-]{8,64}')


def public_user(row):
    """A user row without the password hash, with dates/decimals turned into text."""
    if not row:
        return None
    user = {k: (str(v) if isinstance(v, (datetime, Decimal)) else v) for k, v in dict(row).items()
            if k not in ('password_hash', 'token_version', 'failed_logins', 'locked_until')}
    user['is_admin'] = user['id'] in config.ADMIN_USER_IDS or user['id'] == config.SUPER_ADMIN_ID
    if not user['is_admin']:
        import staff_service
        user['is_admin'] = staff_service.is_admin_id(user['id'])           # invited staff members
    return user


def _fingerprint(password_hash):
    return hashlib.sha256(password_hash.encode()).hexdigest()[:16]


def revoke_all_sessions(con, user_id):
    """Mark every signed-in device of this account as signed out (used with a token-version bump)."""
    con.execute('UPDATE user_sessions SET revoked_at=NOW() WHERE user_id=%s AND revoked_at IS NULL', (user_id,))


def _open_session(con, user_id):
    """Record this sign-in as a device in the user's "where you're signed in" list; the token carries its id."""
    import security_service                      # (imported here: it needs the database module, which needs nothing from this file)
    ip, _fingerprint_, label = security_service._device()
    sid = secrets.token_hex(16)
    con.execute('INSERT INTO user_sessions(user_id, sid, device_label, ip) VALUES(%s,%s,%s,%s)', (user_id, sid, label[:80], ip))
    con.execute("""DELETE FROM user_sessions WHERE user_id=%s AND id NOT IN
                   (SELECT id FROM user_sessions WHERE user_id=%s ORDER BY created_at DESC LIMIT 30)""", (user_id, user_id))
    return sid


def make_token(user_id, password_hash, admin_mfa_verified=False):
    """Create a signed login token; optionally mark admin MFA as verified.

    The token carries the account's "token version". "Log out of all devices" raises that number,
    which makes every token issued before it stop working."""
    with db() as con:
        row = con.execute('SELECT token_version FROM users WHERE id=%s', (user_id,)).fetchone()
        sid = _open_session(con, user_id) if row and has_request_context() else None     # (scripts and tests make tokens without a browser)
    return serializer.dumps([
        user_id,
        _fingerprint(password_hash),
        bool(admin_mfa_verified),
        int(row['token_version']) if row else 0,
        sid or ''
    ])

def make_admin_mfa_challenge(user_id, password_hash):
    """Create a five-minute challenge token for an admin completing MFA sign-in."""
    return admin_mfa_challenge_serializer.dumps(
        [user_id, _fingerprint(password_hash)]
    )


def read_admin_mfa_challenge(token):
    """Read a valid, unexpired admin MFA challenge token."""
    return admin_mfa_challenge_serializer.loads(token, max_age=300)


def current_user():
    """The signed-in user for this request (read from the bearer token), or None for guests."""
    if hasattr(g, '_user'):
        return g._user               # already worked out earlier in this request

    g._user = None
    header = request.headers.get('Authorization', '')

    if header.startswith('Bearer '):
        try:
            payload = serializer.loads(
                header[7:],
                max_age=config.TOKEN_MAX_AGE
            )

            if not isinstance(payload, list) or len(payload) not in (2, 3, 4, 5):
                return g._user

            user_id, fingerprint = payload[:2]
            admin_mfa_verified = bool(payload[2]) if len(payload) >= 3 else False
            version = payload[3] if len(payload) >= 4 else 0           # older tokens count as version 0
            sid = str(payload[4]) if len(payload) == 5 and payload[4] else ''

            with db() as con:
                row = con.execute(
                    f'SELECT {USER_COLUMNS},password_hash,token_version FROM users WHERE id=%s',
                    (user_id,)
                ).fetchone()
                if row and sid:                                   # a device that was signed out from the devices list stops working at once
                    session_row = con.execute(
                        "SELECT revoked_at, last_seen < NOW() - INTERVAL '10 minutes' AS stale FROM user_sessions WHERE sid=%s AND user_id=%s",
                        (sid, user_id)).fetchone()
                    if not session_row or session_row['revoked_at']:
                        row = None
                    elif session_row['stale']:
                        con.execute('UPDATE user_sessions SET last_seen=NOW() WHERE sid=%s', (sid,))

            if row and row['token_version'] == version and hmac.compare_digest(
                _fingerprint(row['password_hash']),
                str(fingerprint)
            ):
                g._user = public_user(row)
                g._user['_admin_mfa_verified'] = admin_mfa_verified
                g._user['_sid'] = sid

        except (BadSignature, SignatureExpired, TypeError, ValueError):
            pass                     # bad or expired token: treat as a guest

    return g._user


def visitor_id():
    """The random id the browser keeps for guests (sent in the X-Visitor-Id header), or '' if missing/invalid."""
    value = request.headers.get('X-Visitor-Id', '')
    return value if VISITOR_ID_PATTERN.fullmatch(value) else ''


def require_login(fn):
    """Route decorator: any signed-in user. The user is available as `g.user`."""
    @wraps(fn)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user:
            return jsonify(error='Please sign in first.', needs_auth=True), 401
        g.user = user
        return fn(*args, **kwargs)
    return wrapped


def require_admin(fn=None, *, allow_setup=False, perm=None):
    """Allow only admins. Two-step login is compulsory: an admin who has not set up an authenticator yet can reach ONLY the
    set-up routes (allow_setup=True) until they have. Afterwards every admin call needs the code.
    Plain @require_admin = the super admin and older admins only. Staff members get in only where a permission is named
    (see require_perm), and only if their role (or an extra grant) includes it."""
    if fn is None:
        return lambda f: require_admin(f, allow_setup=allow_setup, perm=perm)

    @wraps(fn)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user:
            return jsonify(error='Please sign in first.', needs_auth=True), 401

        if not user['is_admin']:
            return jsonify(error='This area is for the marketplace admin only.'), 403

        with db() as con:
            mfa = con.execute(
                """SELECT enabled_at
                   FROM admin_mfa
                   WHERE admin_user_id=%s AND enabled_at IS NOT NULL""",
                (user['id'],)
            ).fetchone()

        if not mfa:
            if not allow_setup and not config.local_dev_active():
                return jsonify(error='Set up your authenticator app first. Admin tools unlock after that.', mfa_setup_required=True), 403
        elif not user.get('_admin_mfa_verified', False):
            return jsonify(
                error='Sign in again and enter your authenticator code to access admin tools.',
                mfa_required=True
            ), 403

        import staff_service
        who = staff_service.principal(user)
        if not who:
            return jsonify(error='This admin account is not active.'), 403
        if who['kind'] == 'staff' and not perm and not allow_setup:
            return jsonify(error='Your role does not include this tool.'), 403
        if perm and perm not in who['perms']:
            return jsonify(error='Your role does not include this action.', missing_permission=perm), 403
        sid = user.get('_sid')
        if sid and who['kind'] != 'legacy':                       # staff and the super admin are signed out after a quiet spell
            with db() as con:
                seen = con.execute("SELECT last_seen < NOW() - make_interval(mins => %s) AS idle FROM user_sessions WHERE sid=%s", (config.ADMIN_IDLE_MINUTES, sid)).fetchone()
                if seen and seen['idle']:
                    con.execute('UPDATE user_sessions SET revoked_at=NOW() WHERE sid=%s', (sid,))
                    return jsonify(error='You were signed out after a quiet spell. Please sign in again.', needs_auth=True), 401
                con.execute('UPDATE user_sessions SET last_seen=NOW() WHERE sid=%s', (sid,))

        g.user = user
        g.staff = who
        return fn(*args, **kwargs)

    return wrapped


def require_perm(perm):
    """Route decorator: an admin whose role (or extra grant) includes this permission. The super admin has them all."""
    return require_admin(perm=perm)


def require_role(role):
    """Route decorator: only a 'buyer' or only a 'trader' may use this route."""
    def decorator(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            user = current_user()
            if not user:
                return jsonify(error='Please sign in or create an account first.', needs_auth=True), 401
            if user['role'] != role:
                return jsonify(error=f'This action requires a {role} account.'), 403
            g.user = user
            return fn(*args, **kwargs)
        return wrapped
    return decorator
