"""The staff system: who the admins are, invitations, countries, extra permissions, the audit log, product cases, trader controls,
notices and appeals. Everything an admin does here is checked against their role, their country and their action PIN, and logged."""
import csv
import hashlib
import io
import re
import secrets
from datetime import datetime, timedelta, timezone

import psycopg
from flask import Blueprint, Response, g, jsonify, request
from werkzeug.security import generate_password_hash

import config
import countries
import payment_providers
import payment_service
from decimal import Decimal, InvalidOperation
import email_service
import escrow_service
import moderation
import staff_service as ss
from auth import USER_COLUMNS, make_token, require_admin, require_login, require_perm, require_role, revoke_all_sessions
from database import db
from helpers import iso, json_body, like_term, too_many_requests

bp = Blueprint('staff_admin', __name__)
EMAIL_PATTERN = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
ROLES = ('moderator', 'support', 'finance', 'lead')


def _too_many():
    return jsonify(error='Too many attempts. Please wait a few minutes.'), 429


def _page(default=30):
    try:
        return max(1, int(request.args.get('page', 1))), min(100, max(1, int(request.args.get('per', default))))
    except ValueError:
        return 1, default


def _name(row):
    return (f"{row['first_name']} {row['last_name']}".strip() if row.get('first_name') else '') or row.get('username', '')


def _short_name(row):
    return f"{row['first_name']} {row['last_name'][:1]}.".strip() if row.get('first_name') else row.get('username', '')


# ====================================================================================== who am I
@bp.get('/api/staff/me')
@require_perm('overview.view')
def staff_me():
    p = g.staff
    with db() as con:
        pin = ss.has_pin(con, p['id'])
        grants = con.execute("SELECT id, permission, reason, granted_at, expires_at FROM staff_grants WHERE user_id=%s AND revoked_at IS NULL "
                             "AND (expires_at IS NULL OR expires_at > NOW()) ORDER BY id", (p['id'],)).fetchall()
        sessions = con.execute("SELECT COUNT(*) AS n FROM user_sessions WHERE user_id=%s AND revoked_at IS NULL", (p['id'],)).fetchone()['n']
    return jsonify(id=p['id'], name=p['name'], kind=p['kind'], role=p['role'], role_label=ss.ROLE_LABELS.get(p['role'], 'Super admin' if p['kind'] == 'super' else 'Admin'),
                   country=p['country'], perms=sorted(p['perms']), pin_set=pin, sessions=sessions,
                   extras=[{'id': x['id'], 'permission': x['permission'], 'label': ss.PERMISSIONS.get(x['permission'], x['permission']), 'reason': x['reason'],
                            'expires_at': iso(x['expires_at'])} for x in grants],
                   permission_labels=ss.PERMISSIONS, is_super=p['kind'] == 'super', legacy=p['kind'] == 'legacy')


@bp.post('/api/staff/pin')
@require_perm('overview.view')
def set_my_pin():
    data = json_body()
    if too_many_requests(f'staff-pin:{g.user["id"]}', 10, 600):
        return _too_many()
    new, again = str(data.get('pin', '')).strip(), str(data.get('pin_again', data.get('pin', ''))).strip()
    problem = ss.pin_problem(new)
    if problem:
        return jsonify(error=problem), 400
    if new != again:
        return jsonify(error='The two PINs do not match.'), 400
    with db() as con:
        if ss.has_pin(con, g.user['id']):
            err = ss.check_pin(con, g.user['id'], str(data.get('current_pin', '')).strip())
            if err:
                return jsonify(error=err[0]), err[1]
        elif not ss.check_password(con, g.user['id'], data.get('password')):            # the very first PIN needs the password
            return jsonify(error='Enter your account password to set your first PIN.', password_required=True), 400
        ss.set_pin(con, g.user['id'], new)
        if g.user.get('_sid'):
            con.execute('UPDATE user_sessions SET revoked_at=NOW() WHERE user_id=%s AND sid<>%s AND revoked_at IS NULL', (g.user['id'], g.user['_sid']))
        ss.log(con, g.staff, 'pin.changed', 'security', target_type='staff', target_id=g.user['id'], target_label=g.staff['name'])
    return jsonify(message='PIN saved. Other devices were signed out.')


# ====================================================================================== invitations (super admin)
def _invite_dict(r):
    return {'id': r['id'], 'email': r['email'], 'role': r['role'], 'country': r['country'], 'expires_at': iso(r['expires_at']),
            'created_at': iso(r['created_at']), 'status': 'used' if r['used_at'] else 'revoked' if r['revoked_at'] else
            'expired' if r['expires_at'] < datetime.now(timezone.utc) else 'pending'}


def _send_invite(email, role, country, token, expires_at):
    base = config.INVITE_BASE_URL or ''
    link = f'{base}/?staff-invite={token}'
    text = (f'You were invited to join STECH MART as {ss.ROLE_LABELS[role]} for {country.upper()}.\n\nOpen this one-time link to create your admin account:\n{link}\n\n'
            f'It works once and expires on {expires_at.strftime("%d %b %Y %H:%M")} UTC. If you did not expect this, ignore this email.')
    sent = email_service.send_email(email, 'Your STECH MART admin invitation', text)
    return link, sent


@bp.post('/api/staff/invites')
@require_perm('staff.manage')
def create_invite():
    data = json_body()
    email = str(data.get('email', '')).strip().lower()
    role, country = str(data.get('role', '')), str(data.get('country', '')).strip().lower()
    try:
        hours = int(data.get('hours', 48))
    except (TypeError, ValueError):
        hours = 48
    if not EMAIL_PATTERN.match(email) or len(email) > 160:
        return jsonify(error='Enter a valid email address.'), 400
    if role not in ROLES:
        return jsonify(error='Choose a role.'), 400
    if not 1 <= hours <= 168:
        return jsonify(error='The link can last from 1 hour to 7 days.'), 400
    with db() as con:
        needed = ss.confirm(con, data, password=True)
        if needed:
            return needed
        limit, _ = ss.country_limit(con, country)
        if limit is None:
            return jsonify(error='That country is not set up yet. Add it under Countries first.'), 400
        if ss.seat_count(con, country) >= limit:
            return jsonify(error=f'{country.upper()} already has its {limit} admin seat{"" if limit == 1 else "s"} in use (pending invites count). Raise the limit or cancel an invite first.'), 409
        if con.execute('SELECT 1 FROM users WHERE LOWER(email)=%s', (email,)).fetchone():
            return jsonify(error='That email already has a STECH MART account. Staff use a dedicated email address.'), 409
        con.execute("UPDATE staff_invites SET revoked_at=NOW() WHERE email=%s AND used_at IS NULL AND revoked_at IS NULL", (email,))
        token = secrets.token_urlsafe(32)
        expires = datetime.now(timezone.utc) + timedelta(hours=hours)
        row = con.execute('INSERT INTO staff_invites(token_hash, email, role, country, expires_at, created_by) VALUES(%s,%s,%s,%s,%s,%s) RETURNING *',
                          (hashlib.sha256(token.encode()).hexdigest(), email, role, country, expires, g.user['id'])).fetchone()
        ss.log(con, g.staff, 'staff.invite', 'staff', target_type='invite', target_id=row['id'], target_label=email, impact=True, country=country,
               after={'role': role, 'country': country, 'hours': hours})
    link, sent = _send_invite(email, role, country, token, expires)
    return jsonify(message='Invitation created.' + (' It was emailed.' if sent else ' Email is not set up, so copy the link and send it yourself.'),
                   invite=_invite_dict(row), link=link, emailed=bool(sent))


@bp.get('/api/staff/invites')
@require_perm('staff.manage')
def list_invites():
    with db() as con:
        rows = con.execute('SELECT * FROM staff_invites ORDER BY id DESC LIMIT 100').fetchall()
    return jsonify(invites=[_invite_dict(r) for r in rows])


@bp.post('/api/staff/invites/<int:invite_id>/revoke')
@require_perm('staff.manage')
def revoke_invite(invite_id):
    data = json_body()
    with db() as con:
        needed = ss.confirm(con, data)
        if needed:
            return needed
        row = con.execute('UPDATE staff_invites SET revoked_at=NOW() WHERE id=%s AND used_at IS NULL AND revoked_at IS NULL RETURNING email, country', (invite_id,)).fetchone()
        if not row:
            return jsonify(error='This invitation is not pending.'), 404
        ss.log(con, g.staff, 'staff.invite_cancelled', 'staff', target_type='invite', target_id=invite_id, target_label=row['email'], country=row['country'])
    return jsonify(message='Invitation cancelled. The link no longer works.')


@bp.post('/api/staff/invites/<int:invite_id>/resend')
@require_perm('staff.manage')
def resend_invite(invite_id):
    data = json_body()
    with db() as con:
        needed = ss.confirm(con, data)
        if needed:
            return needed
        old = con.execute('SELECT * FROM staff_invites WHERE id=%s AND used_at IS NULL', (invite_id,)).fetchone()
        if not old:
            return jsonify(error='This invitation was already used.'), 404
        token = secrets.token_urlsafe(32)
        expires = datetime.now(timezone.utc) + timedelta(hours=48)
        con.execute('UPDATE staff_invites SET revoked_at=NOW() WHERE id=%s', (invite_id,))
        row = con.execute('INSERT INTO staff_invites(token_hash, email, role, country, expires_at, created_by) VALUES(%s,%s,%s,%s,%s,%s) RETURNING *',
                          (hashlib.sha256(token.encode()).hexdigest(), old['email'], old['role'], old['country'], expires, g.user['id'])).fetchone()
        ss.log(con, g.staff, 'staff.invite_resent', 'staff', target_type='invite', target_id=row['id'], target_label=old['email'], country=old['country'])
    link, sent = _send_invite(old['email'], old['role'], old['country'], token, expires)
    return jsonify(message='A fresh link was created.' + (' It was emailed.' if sent else ''), invite=_invite_dict(row), link=link)


def _open_invite(con, token):
    return con.execute('SELECT * FROM staff_invites WHERE token_hash=%s AND used_at IS NULL AND revoked_at IS NULL AND expires_at > NOW()',
                       (hashlib.sha256(str(token or '').encode()).hexdigest(),)).fetchone()


@bp.get('/api/staff/invite/<token>')
def invite_info(token):
    if too_many_requests('staff-invite-view', 30, 600):
        return _too_many()
    with db() as con:
        row = _open_invite(con, token)
    if not row:
        return jsonify(error='This invitation is not valid any more. Ask the super admin for a new one.'), 404
    return jsonify(email=row['email'], role=row['role'], role_label=ss.ROLE_LABELS[row['role']], country=row['country'], expires_at=iso(row['expires_at']))


@bp.post('/api/staff/invite/accept')
def accept_invite():
    """The invited person chooses their details. The link itself proves the email address is theirs."""
    if too_many_requests('staff-invite-accept', 10, 600):
        return _too_many()
    data = json_body()
    first, last = str(data.get('first_name', '')).strip(), str(data.get('last_name', '')).strip()
    username, password, phone = str(data.get('username', '')).strip(), str(data.get('password', '')), str(data.get('phone', '')).strip()
    if not first or not last or len(first) > 80 or len(last) > 80 or len(phone) > 40:
        return jsonify(error='Enter your first and last name.'), 400
    if not 3 <= len(username) <= 30 or not re.fullmatch(r'[A-Za-z0-9_.-]+', username):
        return jsonify(error='Username must be 3–30 characters (letters, numbers, dots, underscores or hyphens).'), 400
    if not 10 <= len(password) <= 128:
        return jsonify(error='Admin passwords need at least 10 characters.'), 400
    try:
        with db() as con:
            invite = _open_invite(con, data.get('token'))
            if not invite:
                return jsonify(error='This invitation is not valid any more. Ask the super admin for a new one.'), 404
            row = con.execute(f"INSERT INTO users(role,first_name,last_name,username,email,phone,password_hash,store_name,country,email_verified_at) "
                              f"VALUES('buyer',%s,%s,%s,%s,%s,%s,'',%s,NOW()) RETURNING {USER_COLUMNS}",
                              (first, last, username, invite['email'], phone, generate_password_hash(password), invite['country'])).fetchone()
            con.execute('INSERT INTO staff_members(user_id, role, country, invited_by) VALUES(%s,%s,%s,%s)', (row['id'], invite['role'], invite['country'], invite['created_by']))
            con.execute('UPDATE staff_invites SET used_at=NOW(), used_by=%s WHERE id=%s', (row['id'], invite['id']))
            pw = con.execute('SELECT password_hash FROM users WHERE id=%s', (row['id'],)).fetchone()['password_hash']
            ss.log(con, None, 'staff.joined', 'staff', target_type='staff', target_id=row['id'], target_label=f'{first} {last}', country=invite['country'],
                   after={'role': invite['role']}, actor_override={'id': row['id'], 'name': f'{first} {last}', 'role': invite['role'], 'country': invite['country']})
            if config.SUPER_ADMIN_ID:
                escrow_service.notify(con, config.SUPER_ADMIN_ID, 'A new admin joined', f"{first} {last} accepted the {invite['role']} invitation for {invite['country'].upper()}.", 'admin')
    except psycopg.errors.UniqueViolation:
        return jsonify(error='That username is already taken. Choose another.'), 409
    from auth import public_user
    return jsonify(message='Welcome! Next, set up your authenticator app and your action PIN.', token=make_token(row['id'], pw), user=public_user(row))


# ====================================================================================== members (super admin)
def _member_dict(r, extras):
    return {'id': r['user_id'], 'name': _name(r), 'email': r.get('email', ''), 'role': r['role'], 'role_label': ss.ROLE_LABELS.get(r['role'], r['role']),
            'country': r['country'], 'status': r['status'], 'kind': 'staff', 'extras': extras, 'created_at': iso(r['created_at']),
            'last_active': iso(r.get('last_seen')), 'pin_set': bool(r.get('pin_set'))}


@bp.get('/api/staff/members')
@require_perm('staff.manage')
def list_members():
    with db() as con:
        rows = con.execute("""SELECT s.*, u.first_name, u.last_name, u.username, u.email,
                                     (SELECT MAX(last_seen) FROM user_sessions x WHERE x.user_id=s.user_id) AS last_seen,
                                     EXISTS(SELECT 1 FROM staff_pins p WHERE p.user_id=s.user_id) AS pin_set
                              FROM staff_members s JOIN users u ON u.id=s.user_id ORDER BY s.country, s.created_at""").fetchall()
        grants = con.execute("SELECT user_id, id, permission, reason, granted_at, expires_at FROM staff_grants WHERE revoked_at IS NULL AND (expires_at IS NULL OR expires_at > NOW()) ORDER BY id").fetchall()
        legacy_ids = [i for i in config.ADMIN_USER_IDS if i != config.SUPER_ADMIN_ID and i not in {r['user_id'] for r in rows}]
        legacy = con.execute('SELECT id, first_name, last_name, username, email FROM users WHERE id = ANY(%s)', (legacy_ids,)).fetchall() if legacy_ids else []
    by_user = {}
    for x in grants:
        by_user.setdefault(x['user_id'], []).append({'id': x['id'], 'permission': x['permission'], 'label': ss.PERMISSIONS.get(x['permission'], x['permission']),
                                                    'reason': x['reason'], 'granted_at': iso(x['granted_at']), 'expires_at': iso(x['expires_at'])})
    members = [_member_dict(r, by_user.get(r['user_id'], [])) for r in rows]
    members += [{'id': r['id'], 'name': _name(r), 'email': r['email'], 'role': 'legacy', 'role_label': 'Older admin (all countries)', 'country': None,
                 'status': 'active', 'kind': 'legacy', 'extras': [], 'created_at': None, 'last_active': None, 'pin_set': False} for r in legacy]
    return jsonify(members=members, roles=[{'id': r, 'label': ss.ROLE_LABELS[r], 'permissions': sorted(ss.ROLE_PERMS[r])} for r in ROLES],
                   grantable=[{'id': k, 'label': v} for k, v in ss.PERMISSIONS.items()])


@bp.patch('/api/staff/members/<int:user_id>')
@require_perm('staff.manage')
def update_member(user_id):
    """Change a staff member's role or suspend / restore them. Needs PIN; suspending also ends their sessions."""
    data = json_body()
    role, status = data.get('role'), data.get('status')
    reason = moderation.reason_text(data.get('reason'), 10)
    if user_id == g.user['id']:
        return jsonify(error='You cannot change your own access.'), 400
    if role is not None and role not in ROLES:
        return jsonify(error='Choose a valid role.'), 400
    if status is not None and status not in ('active', 'suspended'):
        return jsonify(error='Choose active or suspended.'), 400
    if not reason:
        return jsonify(error='Write a short reason (10+ characters).'), 400
    with db() as con:
        row = con.execute('SELECT s.*, u.first_name, u.last_name, u.username FROM staff_members s JOIN users u ON u.id=s.user_id WHERE s.user_id=%s FOR UPDATE OF s', (user_id,)).fetchone()
        if not row:
            return jsonify(error='Staff member not found.'), 404
        needed = ss.confirm(con, data, password=True)
        if needed:
            return needed
        if role and role != row['role']:
            con.execute('UPDATE staff_members SET role=%s WHERE user_id=%s', (role, user_id))
            ss.log(con, g.staff, 'staff.role_changed', 'staff', target_type='staff', target_id=user_id, target_label=_name(row), reason=reason, impact=True,
                   country=row['country'], before={'role': row['role']}, after={'role': role})
            escrow_service.notify(con, user_id, 'Your admin role changed', f'You are now {ss.ROLE_LABELS[role]}.', 'admin')
        if status and status != row['status']:
            con.execute('UPDATE staff_members SET status=%s, suspended_at=CASE WHEN %s=\'suspended\' THEN NOW() ELSE NULL END, suspend_reason=%s WHERE user_id=%s',
                        (status, status, reason if status == 'suspended' else '', user_id))
            if status == 'suspended':
                revoke_all_sessions(con, user_id)
            ss.log(con, g.staff, 'staff.suspended' if status == 'suspended' else 'staff.restored', 'staff', target_type='staff', target_id=user_id,
                   target_label=_name(row), reason=reason, impact=True, country=row['country'], before={'status': row['status']}, after={'status': status})
    return jsonify(message='Saved.')


@bp.post('/api/staff/members/convert')
@require_perm('staff.manage')
def convert_legacy():
    """Turn an older admin (listed in ADMIN_USER_IDS) into a proper staff member with a role and a country."""
    data = json_body()
    uid, role, country = data.get('user_id'), str(data.get('role', '')), str(data.get('country', '')).lower()
    if not isinstance(uid, int) or uid not in config.ADMIN_USER_IDS or uid == config.SUPER_ADMIN_ID:
        return jsonify(error='Choose one of the older admins.'), 400
    if role not in ROLES:
        return jsonify(error='Choose a role.'), 400
    with db() as con:
        needed = ss.confirm(con, data, password=True)
        if needed:
            return needed
        limit, _ = ss.country_limit(con, country)
        if limit is None or ss.seat_count(con, country) >= limit:
            return jsonify(error='That country has no free admin seat.'), 409
        con.execute('INSERT INTO staff_members(user_id, role, country, invited_by) VALUES(%s,%s,%s,%s) ON CONFLICT (user_id) DO NOTHING', (uid, role, country, g.user['id']))
        ss.log(con, g.staff, 'staff.converted', 'staff', target_type='staff', target_id=uid, target_label=f'#{uid}', impact=True, country=country, after={'role': role})
    return jsonify(message='Done. They now work as staff of that country.')


# ====================================================================================== extra permissions (super admin)
@bp.post('/api/staff/members/<int:user_id>/grants')
@require_perm('staff.manage')
def grant_permissions(user_id):
    data = json_body()
    perms = [x for x in (data.get('permissions') or []) if isinstance(x, str)]
    if not perms or any(x not in ss.GRANTABLE for x in perms):
        return jsonify(error='Choose one or more permissions from the list.'), 400
    reason = moderation.reason_text(data.get('reason'), 10)
    if not reason:
        return jsonify(error='Write why this person needs it (10+ characters).'), 400
    hours = data.get('expires_hours')
    if hours is not None:
        try:
            hours = int(hours)
        except (TypeError, ValueError):
            return jsonify(error='Choose when it expires.'), 400
        if not 1 <= hours <= 24 * 90:
            return jsonify(error='An extra permission can last 1 hour to 90 days, or until you reverse it.'), 400
    with db() as con:
        row = con.execute('SELECT s.country, u.first_name, u.last_name, u.username FROM staff_members s JOIN users u ON u.id=s.user_id WHERE s.user_id=%s', (user_id,)).fetchone()
        if not row:
            return jsonify(error='Only invited staff members can receive extra permissions.'), 404
        needed = ss.confirm(con, data, password=True)         # password AND PIN
        if needed:
            return needed
        expires = (datetime.now(timezone.utc) + timedelta(hours=hours)) if hours else None
        ids = [con.execute('INSERT INTO staff_grants(user_id, permission, reason, granted_by, expires_at) VALUES(%s,%s,%s,%s,%s) RETURNING id',
                           (user_id, x, reason, g.user['id'], expires)).fetchone()['id'] for x in perms]
        ss.log(con, g.staff, 'staff.grant', 'staff', target_type='staff', target_id=user_id, target_label=_name(row), reason=reason, impact=True,
               country=row['country'], after={'permissions': perms, 'expires': iso(expires)})
        escrow_service.notify(con, user_id, 'You were given extra permissions', ', '.join(ss.PERMISSIONS[x] for x in perms), 'admin')
    return jsonify(message='Permissions granted.', grant_ids=ids)


@bp.post('/api/staff/grants/<int:grant_id>/revoke')
@require_perm('staff.manage')
def revoke_grant(grant_id):
    data = json_body()
    with db() as con:
        needed = ss.confirm(con, data, password=True)
        if needed:
            return needed
        row = con.execute('UPDATE staff_grants SET revoked_at=NOW(), revoked_by=%s WHERE id=%s AND revoked_at IS NULL RETURNING user_id, permission', (g.user['id'], grant_id)).fetchone()
        if not row:
            return jsonify(error='This permission was already removed.'), 404
        who = con.execute('SELECT u.first_name, u.last_name, u.username, s.country FROM users u LEFT JOIN staff_members s ON s.user_id=u.id WHERE u.id=%s', (row['user_id'],)).fetchone()
        ss.log(con, g.staff, 'staff.grant_reversed', 'staff', target_type='staff', target_id=row['user_id'], target_label=_name(who), impact=True,
               country=who['country'] or '', after={'permission': row['permission']})
        escrow_service.notify(con, row['user_id'], 'An extra permission was removed', ss.PERMISSIONS.get(row['permission'], row['permission']), 'admin')
    return jsonify(message='Permission removed immediately.')


@bp.post('/api/staff/members/<int:user_id>/grants/revoke-all')
@require_perm('staff.manage')
def revoke_all_grants(user_id):
    data = json_body()
    with db() as con:
        needed = ss.confirm(con, data, password=True)
        if needed:
            return needed
        n = con.execute('UPDATE staff_grants SET revoked_at=NOW(), revoked_by=%s WHERE user_id=%s AND revoked_at IS NULL', (g.user['id'], user_id)).rowcount
        who = con.execute('SELECT u.first_name, u.last_name, u.username, s.country FROM users u LEFT JOIN staff_members s ON s.user_id=u.id WHERE u.id=%s', (user_id,)).fetchone()
        if who and n:
            ss.log(con, g.staff, 'staff.grants_cleared', 'staff', target_type='staff', target_id=user_id, target_label=_name(who), impact=True, country=who['country'] or '', after={'removed': n})
            escrow_service.notify(con, user_id, 'Your extra permissions were removed', '', 'admin')
    return jsonify(message=f'{n} extra permission{"" if n == 1 else "s"} removed.')


# ====================================================================================== countries (super admin)
def _country_dict(con, r):
    return {'country': r['country'], 'name': r['name'], 'admin_limit': r['admin_limit'], 'launched': r['launched'], 'seats_used': ss.seat_count(con, r['country']),
            'dial_code': r['dial_code'], 'currency': r['currency'], 'currency_symbol': r['currency_symbol'], 'currency_decimals': r['currency_decimals'],
            'payment_provider': r['payment_provider'], 'payouts_open': r['payouts_open'], 'subscriptions_open': bool(r['subscriptions_open']) if r['subscriptions_open'] is not None else r['country'] == 'ng', 'subscriptions_start_at': iso(r['subscriptions_start_at']), 'payout_bank_country': r['payout_bank_country'], 'account_min': r['account_min'], 'account_max': r['account_max'], 'resolve_accounts': r['resolve_accounts'], 'min_payout': float(r['min_payout']) if r['min_payout'] is not None else None, 'payouts_ready': bool(payment_providers.payout_rules(con, r['country']) and payment_providers.payout_rules(con, r['country'])['open']), 'payments_ready': bool(payment_providers.provider_for_country(con, r['country'])[0]),
            'traders': con.execute("SELECT COUNT(*)::int AS n FROM users WHERE role='trader' AND country=%s", (r['country'],)).fetchone()['n']}


@bp.get('/api/staff/countries')
@require_perm('staff.manage')
def list_countries():
    with db() as con:
        rows = con.execute('SELECT * FROM country_settings ORDER BY country').fetchall()
        out = [_country_dict(con, r) for r in rows]
    catalogue = [{'code': k, 'name': v[0], 'dial_code': v[1], 'currency': v[2], 'currency_symbol': v[3], 'currency_decimals': v[4]} for k, v in sorted(countries.CATALOGUE.items(), key=lambda kv: kv[1][0])]
    return jsonify(countries=out, catalogue=catalogue)


LIMIT_FIELDS = (('per_unverified', 'payout_limit_per_unverified'), ('per_verified', 'payout_limit_per_verified'),
                ('daily_unverified', 'payout_limit_daily_unverified'), ('daily_verified', 'payout_limit_daily_verified'))


@bp.get('/api/staff/countries/<code>/payout-limits')
@require_perm('payout.limits')
def get_payout_limits(code):
    """A country's automatic payout limits: what it has saved, and what applies now (saved value, else the code default)."""
    import payout_rules
    code = countries.valid_code(code) or ''
    with db() as con:
        row = con.execute('SELECT * FROM country_settings WHERE country=%s', (code,)).fetchone()
    if not row:
        return jsonify(error='That country is not set up.'), 404
    if not ss.can_see_country(g.staff, code):
        return jsonify(error='That country belongs to another team.'), 403
    now = payout_rules.limits_for(row)
    return jsonify(country=code, currency=row['currency'], symbol=row['currency_symbol'], auto_payout=bool(row['auto_payout']),
                   transfers_ready=bool(config.AUTO_PAYOUT_ENABLED and payment_providers.transfer_supported(row['payment_provider'], row['currency'])),
                   can_switch_on=g.staff['country'] is None,
                   saved={k: (float(row[col]) if row[col] is not None else None) for k, col in LIMIT_FIELDS},
                   applies={k: (float(v) if v is not None else None) for k, v in now.items()})


@bp.put('/api/staff/countries/<code>/auto-payout')
@require_perm('payout.limits')
def switch_auto_payout(code):
    """Turn automatic bank transfers on or off for a country. Anyone with the limits permission can turn them OFF at once;
    only the super admin can turn them ON, and only when everything needed is in place."""
    import payout_rules
    code = countries.valid_code(code) or ''
    data = json_body()
    enable = bool(data.get('enabled'))
    with db() as con:
        row = con.execute('SELECT * FROM country_settings WHERE country=%s', (code,)).fetchone()
        if not row:
            return jsonify(error='That country is not set up.'), 404
        if not ss.can_see_country(g.staff, code):
            return jsonify(error='That country belongs to another team.'), 403
        if enable:
            if g.staff['country'] is not None:
                return jsonify(error='Only the super admin can turn automatic payouts on.'), 403
            lim = payout_rules.limits_for(row)
            problems = []
            if not config.AUTO_PAYOUT_ENABLED:
                problems.append('AUTO_PAYOUT_ENABLED=1 is not set on Render')
            if not payment_providers.transfer_supported(row['payment_provider'], row['currency']):
                problems.append(f"{row['payment_provider'] or 'no provider'} cannot send transfers in {row['currency']}")
            if not row['payouts_open']:
                problems.append('payouts are not open in this country')
            if any(v is None for v in lim.values()):
                problems.append('the four payout limits are not all set')
            if not row['resolve_accounts']:
                problems.append('the provider cannot check account names here')
            if payout_rules.reconcile(con):
                problems.append('the money check found a mismatch (Payouts → Money check)')
            if problems:
                return jsonify(error='Not ready: ' + '; '.join(problems) + '.'), 409
        needed = ss.confirm(con, data, password=True)
        if needed:
            return needed
        con.execute('UPDATE country_settings SET auto_payout=%s WHERE country=%s', (enable, code))
        ss.log(con, g.staff, 'payout.auto_on' if enable else 'payout.auto_off', 'settings', target_type='country', target_label=row['name'], country=code,
               before={'auto_payout': bool(row['auto_payout'])}, after={'auto_payout': enable}, impact=True)
    return jsonify(message='Automatic payouts are ON for this country.' if enable else 'Automatic payouts are OFF. Every payout now waits for an admin.')


@bp.put('/api/staff/countries/<code>/payout-limits')
@require_perm('payout.limits')
def save_payout_limits(code):
    """Save the four limits (per payout and per day, for verified and unverified traders). An empty value goes back to the default."""
    code = countries.valid_code(code) or ''
    data = json_body()
    new = {}
    for key, col in LIMIT_FIELDS:
        raw = data.get(key)
        if raw in (None, ''):
            new[col] = None
            continue
        try:
            value = Decimal(str(raw)).quantize(Decimal('0.01'))
        except (InvalidOperation, ValueError):
            return jsonify(error='Limits must be numbers.'), 400
        if not Decimal('1') <= value <= Decimal('100000000000'):
            return jsonify(error='Each limit must be above zero.'), 400
        new[col] = value
    with db() as con:
        row = con.execute('SELECT * FROM country_settings WHERE country=%s', (code,)).fetchone()
        if not row:
            return jsonify(error='That country is not set up.'), 404
        if not ss.can_see_country(g.staff, code):
            return jsonify(error='That country belongs to another team.'), 403
        import payout_rules
        merged = payout_rules.limits_for({**dict(row), **new})
        for tier in ('unverified', 'verified'):
            per, day = merged['per_' + tier], merged['daily_' + tier]
            if per is not None and day is not None and per > day:
                return jsonify(error=f'The per-payout limit for {tier} traders cannot be above their daily limit.'), 400
        needed = ss.confirm(con, data)
        if needed:
            return needed
        con.execute('UPDATE country_settings SET payout_limit_per_unverified=%s, payout_limit_per_verified=%s, '
                    'payout_limit_daily_unverified=%s, payout_limit_daily_verified=%s WHERE country=%s',
                    (new['payout_limit_per_unverified'], new['payout_limit_per_verified'], new['payout_limit_daily_unverified'], new['payout_limit_daily_verified'], code))
        ss.log(con, g.staff, 'payout.limits', 'settings', target_type='country', target_label=row['name'], country=code,
               before={k: (str(row[c]) if row[c] is not None else None) for k, c in LIMIT_FIELDS},
               after={k: (str(new[c]) if new[c] is not None else None) for k, c in LIMIT_FIELDS})
    return jsonify(message='Payout limits saved.')


@bp.put('/api/staff/countries/<code>')
@require_perm('staff.manage')
def save_country(code):
    code = code.lower()
    data = json_body()
    if not re.fullmatch(r'[a-z]{2}', code):
        return jsonify(error='Use the two-letter country code.'), 400
    known = countries.CATALOGUE.get(code)
    with db() as con:
        old = con.execute('SELECT * FROM country_settings WHERE country=%s', (code,)).fetchone()
        try:
            limit = int(data.get('admin_limit', old['admin_limit'] if old else 3))
        except (TypeError, ValueError):
            return jsonify(error='The limit must be a number from 1 to 3.'), 400
        if not 1 <= limit <= 3:
            return jsonify(error='A country can have 1 to 3 admins.'), 400
        name = str(data.get('name') or (old['name'] if old else '') or (known[0] if known else '')).strip()[:80]
        dial = re.sub(r'\D', '', str(data.get('dial_code') or (old['dial_code'] if old else '') or (known[1] if known else '')))[:4]
        currency = str(data.get('currency') or (old['currency'] if old else '') or (known[2] if known else '')).strip().upper()
        symbol = str(data.get('currency_symbol') or (old['currency_symbol'] if old else '') or (known[3] if known else currency)).strip()[:6]
        decimals = int(data.get('currency_decimals', old['currency_decimals'] if old else (known[4] if known else 2)))
        provider = str(data.get('payment_provider', old['payment_provider'] if old else '') or '').strip().lower()
        launched = bool(data.get('launched', old['launched'] if old else True))
        # ---- payouts for this country
        payouts_open = bool(data.get('payouts_open', old['payouts_open'] if old else False))
        bank_country = str(data.get('payout_bank_country', old['payout_bank_country'] if old else '') or '').strip().lower()[:40]
        resolve = bool(data.get('resolve_accounts', old['resolve_accounts'] if old else False))
        try:
            acc_min = int(data.get('account_min', old['account_min'] if old else 6)); acc_max = int(data.get('account_max', old['account_max'] if old else 20))
            raw_min = data.get('min_payout', old['min_payout'] if old else None)
            min_payout = None if raw_min in (None, '') else Decimal(str(raw_min)).quantize(Decimal('0.01'))
        except (TypeError, ValueError, InvalidOperation):
            return jsonify(error='Account number lengths and the minimum payout must be numbers.'), 400
        if not 4 <= acc_min <= acc_max <= 30 or (min_payout is not None and min_payout <= 0):
            return jsonify(error='Account numbers must be 4 to 30 digits (shortest not longer than longest), and the minimum payout above zero.'), 400
        if not bank_country and provider:
            bank_country = (payment_providers.payout_country_name(provider, code) or '')
        if payouts_open:
            if not provider or not payment_providers.payout_country_name(provider, code):
                return jsonify(error='Payouts need a ready payment provider that can pay out in this country. Pick one that supports it first.'), 409
            if currency != 'NGN' and min_payout is None:
                return jsonify(error='Set a minimum payout (in this country\'s money) before opening payouts.'), 400
        if not name or not dial or not re.fullmatch(r'[A-Z]{3}', currency) or decimals not in (0, 2):
            return jsonify(error='A country needs a name, a dial code (like 234), a 3-letter currency code and 0 or 2 decimals.'), 400
        if provider and not payment_providers.ready(provider):
            return jsonify(error='That payment provider is not set up on Render yet (or has no adapter), so no country can use it.'), 409
        if old and old['currency'] != currency and con.execute("SELECT 1 FROM users WHERE country=%s AND role='trader' LIMIT 1", (code,)).fetchone():
            return jsonify(error='This country already has traders, so its currency cannot be changed.'), 409
        needed = ss.confirm(con, data, password=True)
        if needed:
            return needed
        used = ss.seat_count(con, code)
        if limit < used:
            return jsonify(error=f'{code.upper()} already uses {used} seat{"" if used == 1 else "s"}. Remove an admin or cancel an invite first.'), 409
        con.execute('INSERT INTO country_settings(country, name, admin_limit, launched, dial_code, currency, currency_symbol, currency_decimals, payment_provider, '
                    'payouts_open, payout_bank_country, account_min, account_max, resolve_accounts, min_payout) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) '
                    'ON CONFLICT (country) DO UPDATE SET admin_limit=EXCLUDED.admin_limit, name=EXCLUDED.name, launched=EXCLUDED.launched, dial_code=EXCLUDED.dial_code, '
                    'currency=EXCLUDED.currency, currency_symbol=EXCLUDED.currency_symbol, currency_decimals=EXCLUDED.currency_decimals, payment_provider=EXCLUDED.payment_provider, '
                    'payouts_open=EXCLUDED.payouts_open, payout_bank_country=EXCLUDED.payout_bank_country, account_min=EXCLUDED.account_min, account_max=EXCLUDED.account_max, '
                    'resolve_accounts=EXCLUDED.resolve_accounts, min_payout=EXCLUDED.min_payout',
                    (code, name, limit, launched, dial, currency, symbol, decimals, provider, payouts_open, bank_country, acc_min, acc_max, resolve, min_payout))
        ss.log(con, g.staff, 'country.settings', 'staff', target_type='country', target_label=code.upper(), impact=True, country=code,
               before={'admin_limit': old['admin_limit'], 'currency': old['currency'], 'payment_provider': old['payment_provider'], 'launched': old['launched'], 'payouts_open': old['payouts_open']} if old else None,
               after={'admin_limit': limit, 'currency': currency, 'payment_provider': provider, 'launched': launched, 'payouts_open': payouts_open})
    countries.refresh_tables()
    return jsonify(message='Saved.')


# ----------------------------------------------------------------------------- subscription prices per country
def _money_input(value, currency):
    """A price in the country's money: above zero, at most 100,000,000, whole units for zero-decimal currencies."""
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    places = 0 if currency in countries.ZERO_DECIMAL else 2
    if not amount.is_finite() or amount <= 0 or amount > 100_000_000 or amount != amount.quantize(Decimal(1).scaleb(-places)):
        return None
    return amount.quantize(Decimal(1).scaleb(-places))


@bp.get('/api/staff/subscriptions')
@require_perm('plan.manage')
def subscription_settings():
    with db() as con:
        cc_sql, cc_args = ss.country_clause(g.staff, 'cs.country')
        rows = con.execute('SELECT cs.* FROM country_settings cs WHERE cs.launched ' + (cc_sql or '') + ' ORDER BY cs.name', cc_args if cc_sql else ()).fetchall()
        out = []
        for r in rows:
            code = r['country']
            if code == 'ng':
                prices = {x['plan']: float(x['price_ngn']) for x in con.execute('SELECT plan, price_ngn FROM trader_subscription_plans').fetchall()}
            else:
                prices = {x['plan']: float(x['amount']) for x in con.execute('SELECT plan, amount FROM subscription_prices WHERE country=%s AND currency=%s', (code, r['currency'])).fetchall()}
            traders = con.execute("SELECT COUNT(*)::int AS n FROM users WHERE role='trader' AND country=%s", (code,)).fetchone()['n']
            out.append({'country': code, 'name': r['name'], 'currency': r['currency'], 'symbol': r['currency_symbol'], 'provider': r['payment_provider'],
                        'open': bool(r['subscriptions_open']) if r['subscriptions_open'] is not None else code == 'ng', 'start_at': iso(r['subscriptions_start_at']),
                        'prices': prices, 'traders': traders,
                        'recurring': payment_providers.ready(r['payment_provider']) and payment_providers.supports_subscriptions(r['payment_provider'], r['currency'])})
    return jsonify(countries=out)


@bp.put('/api/staff/subscriptions/<code>')
@require_perm('plan.manage')
def save_subscription_settings(code):
    """Set a country's plan prices (in its own money), switch paid plans on or off, and set the date charging starts."""
    code = (countries.valid_code(code) or '')
    data = json_body()
    with db() as con:
        needed = ss.confirm(con, data, password=True)
        if needed:
            return needed
        row = con.execute('SELECT * FROM country_settings WHERE country=%s', (code,)).fetchone()
        if not code or not row or not row['launched']:
            return jsonify(error='That country is not open yet.'), 404
        if not ss.can_see_country(g.staff, code):
            return jsonify(error='That country belongs to another team.'), 403
        currency, provider = row['currency'], row['payment_provider']
        old_open = bool(row['subscriptions_open']) if row['subscriptions_open'] is not None else code == 'ng'
        old_start = row['subscriptions_start_at']
        if code == 'ng':
            prices = {x['plan']: Decimal(x['price_ngn']) for x in con.execute('SELECT plan, price_ngn FROM trader_subscription_plans').fetchall()}
        else:
            prices = {x['plan']: x['amount'] for x in con.execute('SELECT plan, amount FROM subscription_prices WHERE country=%s AND currency=%s', (code, currency)).fetchall()}
        new_prices = {}
        for plan in ('monthly', 'yearly'):
            if data.get(plan) not in (None, ''):
                amount = _money_input(data[plan], 'NGN' if code == 'ng' else currency)
                if amount is None:
                    return jsonify(error=f'The {plan} price must be above zero, at most 100,000,000, with {"no decimals" if currency in countries.ZERO_DECIMAL or code == "ng" else "up to 2 decimals"}.'), 400
                new_prices[plan] = amount
        prices.update(new_prices)
        is_open = bool(data['open']) if 'open' in data else old_open
        start_at = old_start
        if 'start_at' in data:
            raw = str(data.get('start_at') or '').strip()
            if raw:
                try:
                    start_at = datetime.fromisoformat(raw).replace(tzinfo=timezone.utc) if 'T' not in raw else datetime.fromisoformat(raw.replace('Z', '+00:00'))
                except ValueError:
                    return jsonify(error='Use a date like 2027-03-01.'), 400
                if start_at > datetime.now(timezone.utc) + timedelta(days=366):
                    return jsonify(error='The start date can be at most a year away.'), 400
            else:
                start_at = None
        if is_open and (code != 'ng'):
            if not payment_providers.ready(provider) or not payment_providers.supports_subscriptions(provider, currency):
                return jsonify(error=f'{provider or "No provider"} cannot run subscriptions in {currency} here. Choose a ready provider that supports it first.'), 409
            if not all(p in prices for p in ('monthly', 'yearly')):
                return jsonify(error='Set both the monthly and the yearly price before opening paid plans.'), 400
        # Prove the provider accepts this currency before anything is saved (Paystack makes one plan per currency).
        codes = {}
        if is_open and code != 'ng':
            existing = {x['plan']: x for x in con.execute('SELECT plan, provider, provider_plan_code FROM subscription_prices WHERE country=%s', (code,)).fetchall()}
            for plan in ('monthly', 'yearly'):
                prev = existing.get(plan)
                reuse = prev['provider_plan_code'] if prev and prev['provider'] == provider else None
                try:
                    codes[plan] = payment_service.paystack_sync_subscription_plan(plan, None, reuse, currency=currency, amount_minor=countries.to_minor(prices[plan], currency))
                except Exception:    # noqa: BLE001
                    import flask
                    flask.current_app.logger.exception('Subscription plan sync failed')
                    return jsonify(error=f'The payment provider would not create the plan in {currency}. Check that {currency} is enabled on that account. Nothing was changed.'), 502
        if code == 'ng':
            for plan, amount in new_prices.items():
                con.execute('UPDATE trader_subscription_plans SET price_ngn=%s, updated_at=NOW() WHERE plan=%s', (int(amount), plan))
        else:
            for plan, amount in new_prices.items():
                con.execute("""INSERT INTO subscription_prices(plan, country, currency, amount, provider) VALUES(%s,%s,%s,%s,%s)
                               ON CONFLICT (plan, country) DO UPDATE SET currency=EXCLUDED.currency, amount=EXCLUDED.amount, updated_at=NOW(),
                               provider_plan_code=CASE WHEN subscription_prices.currency<>EXCLUDED.currency THEN NULL ELSE subscription_prices.provider_plan_code END""",
                            (plan, code, currency, amount, provider))
            for plan, plan_code in codes.items():
                con.execute('UPDATE subscription_prices SET provider_plan_code=%s, provider=%s WHERE plan=%s AND country=%s', (plan_code, provider, plan, code))
        con.execute('UPDATE country_settings SET subscriptions_open=%s, subscriptions_start_at=%s WHERE country=%s', (is_open, start_at, code))
        ss.log(con, g.staff, 'subscriptions.updated', 'settings', target_type='country', target_label=row['name'], country=code,
               before={'open': old_open, 'start_at': iso(old_start)}, after={'open': is_open, 'start_at': iso(start_at), 'prices': {k: str(v) for k, v in prices.items()}})
        # Traders hear about paid plans before they start, never on the day.
        if is_open and (not old_open or start_at != old_start) and (code != 'ng' or start_at):
            when = start_at.strftime('%B %d, %Y') if start_at and start_at > datetime.now(timezone.utc) else 'now'
            cost = ' and '.join(f"{row['currency_symbol']}{prices[p]:,.2f} {p}" for p in ('monthly', 'yearly') if p in prices)
            for t in con.execute("SELECT id FROM users WHERE role='trader' AND country=%s", (code,)).fetchall():
                escrow_service.notify(con, t['id'], 'Paid plans for Pro features',
                                      f'Pro features are paid from {when}: {cost}. Until then everything stays free. You can choose a plan in your dashboard.', 'trader-dashboard')
    return jsonify(message='Saved.')


@bp.get('/api/staff/payments-health')
@require_perm('payout.manage')
def payments_health():
    """Is money arriving? Last signals per provider, a 7-day tally, and orders that need a look."""
    with db() as con:
        last = con.execute("SELECT provider, source, MAX(at) AS at FROM payment_events GROUP BY 1,2").fetchall()
        tally = con.execute("""SELECT result, COUNT(*)::int AS n FROM payment_events WHERE at > NOW() - INTERVAL '7 days' GROUP BY 1 ORDER BY 2 DESC""").fetchall()
        recent = con.execute("SELECT at, provider, source, event, reference, order_id, result FROM payment_events ORDER BY id DESC LIMIT 40").fetchall()
        # A reference exists, the hold is still running, but nothing confirmed after 20 minutes: the buyer may have paid and we never heard.
        silent = con.execute("""SELECT id, total, currency, buyer_currency, payment_reference, created_at FROM orders
                                WHERE status='Awaiting payment' AND payment_reference IS NOT NULL AND created_at < NOW() - INTERVAL '20 minutes'
                                ORDER BY id DESC LIMIT 25""").fetchall()
        refunds = con.execute("SELECT id, total, currency, payment_reference, paid_at FROM orders WHERE status='Refund needed' ORDER BY id DESC LIMIT 25").fetchall()
        mismatches = con.execute("SELECT COUNT(*)::int AS n FROM payment_events WHERE result='Amount mismatch' AND at > NOW() - INTERVAL '30 days'").fetchone()['n']
    return jsonify(providers=payment_providers.status(), last=[dict(r, at=iso(r['at'])) for r in last], tally=tally,
                   recent=[dict(r, at=iso(r['at'])) for r in recent],
                   silent=[dict(r, created_at=iso(r['created_at']), total=float(r['total'])) for r in silent],
                   refunds=[dict(r, paid_at=iso(r['paid_at']), total=float(r['total'])) for r in refunds], mismatches=mismatches)


@bp.get('/api/staff/payments')
@require_perm('staff.manage')
def payments_overview():
    with db() as con:
        rows = con.execute('SELECT country, name, currency, payment_provider, launched FROM country_settings ORDER BY name').fetchall()
        out = [{'country': r['country'], 'name': r['name'], 'currency': r['currency'], 'provider': r['payment_provider'], 'launched': r['launched'],
                'ready': bool(payment_providers.provider_for_country(con, r['country'])[0])} for r in rows]
    return jsonify(providers=payment_providers.status(), countries=out, how_to='On Render add PAYMENT_PROVIDER_2=<name> and PAYMENT_PROVIDER_2_SECRET_KEY=<key> (also _PUBLIC_KEY, _WEBHOOK_SECRET, _MERCHANT where the provider needs them), then redeploy.')


@bp.get('/api/staff/fx-rates')
@require_perm('staff.manage')
def list_fx():
    with db() as con:
        rows = con.execute('SELECT base, quote, rate, margin_pct, updated_at FROM fx_rates ORDER BY base, quote').fetchall()
        currencies = sorted({r['currency'] for r in con.execute('SELECT currency FROM country_settings WHERE launched').fetchall()})
    return jsonify(rates=[{'base': r['base'], 'quote': r['quote'], 'rate': float(r['rate']), 'margin_pct': float(r['margin_pct']), 'updated_at': iso(r['updated_at'])} for r in rows], currencies=currencies)


@bp.put('/api/staff/fx-rates')
@require_perm('staff.manage')
def save_fx():
    data = json_body()
    base, quote = str(data.get('base', '')).upper(), str(data.get('quote', '')).upper()
    try:
        rate, margin = Decimal(str(data.get('rate'))), Decimal(str(data.get('margin_pct', 0)))
    except InvalidOperation:
        return jsonify(error='Enter the rate and margin as numbers.'), 400
    if not re.fullmatch(r'[A-Z]{3}', base) or not re.fullmatch(r'[A-Z]{3}', quote) or base == quote:
        return jsonify(error='Choose two different currencies.'), 400
    if not (Decimal('0.00000001') <= rate <= Decimal('100000000')) or not (0 <= margin <= 15):
        return jsonify(error='The rate must be above zero and the margin between 0 and 15 percent.'), 400
    with db() as con:
        needed = ss.confirm(con, data, password=True)
        if needed:
            return needed
        old = con.execute('SELECT rate, margin_pct FROM fx_rates WHERE base=%s AND quote=%s', (base, quote)).fetchone()
        con.execute('INSERT INTO fx_rates(base, quote, rate, margin_pct, updated_by) VALUES(%s,%s,%s,%s,%s) ON CONFLICT (base, quote) DO UPDATE SET rate=EXCLUDED.rate, '
                    'margin_pct=EXCLUDED.margin_pct, updated_by=EXCLUDED.updated_by, updated_at=NOW()', (base, quote, rate, margin, g.staff['id']))
        ss.log(con, g.staff, 'fx.rate', 'finance', target_type='country', target_label=f'{base}→{quote}', impact=True,
               before={'rate': str(old['rate']), 'margin': str(old['margin_pct'])} if old else None, after={'rate': str(rate), 'margin': str(margin)})
    countries.refresh_tables()
    return jsonify(message=f'1 {base} = {rate} {quote} (+{margin}% margin) saved.')


# ====================================================================================== the audit log and live feed
def _audit_scope(p):
    """What part of the log this admin may read: everything (super), their country, or only their own lines."""
    if 'audit.view_all' in p['perms']:
        return '', []
    if 'audit.view_country' in p['perms']:
        return ('AND country = %s', [p['country']]) if p['country'] else ('', [])
    return 'AND actor_id = %s', [p['id']]


def _audit_dict(r, detail=False):
    out = {'id': r['id'], 'when': iso(r['created_at']), 'who': r['actor_name'], 'actor_id': r['actor_id'], 'role': r['actor_role'], 'country': r['country'].upper(),
           'category': r['category'], 'action': r['action'], 'impact': r['impact'], 'target_type': r['target_type'], 'target_id': r['target_id'],
           'target': r['target_label'], 'reason': r['reason'], 'case_id': r['case_id']}
    if detail:
        out.update(before=r['before'], after=r['after'], ip=r['ip'], device=r['device'], hash=r['hash'][:12])
    return out


def _audit_filters(args, p):
    scope_sql, scope_args = _audit_scope(p)
    where, params = ['TRUE'], []
    if scope_sql:
        where.append(scope_sql[4:]); params += scope_args
    q = (args.get('q') or '').strip()
    if q:
        term = like_term(q)
        clause = '(actor_name ILIKE %s OR action ILIKE %s OR target_label ILIKE %s OR reason ILIKE %s OR ip ILIKE %s'
        params += [term] * 5
        if q.lstrip('#').isdigit():
            clause += ' OR case_id=%s OR id=%s'
            params += [int(q.lstrip('#'))] * 2
        where.append(clause + ')')
    month = args.get('month', '')
    if re.fullmatch(r'\d{4}-\d{2}', month):
        where.append("to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM') = %s"); params.append(month)
    if args.get('country') and re.fullmatch(r'[A-Za-z]{2}', args['country']):
        where.append('country = %s'); params.append(args['country'].lower())
    if str(args.get('admin', '')).isdigit():
        where.append('actor_id = %s'); params.append(int(args['admin']))
    if args.get('type') in ('moderation', 'member', 'staff', 'money', 'security'):
        where.append('category = %s'); params.append(args['type'])
    if args.get('impact') in ('1', 'true'):
        where.append('impact')
    return ' AND '.join(where), params


@bp.get('/api/staff/audit')
@require_perm('overview.view')
def audit_list():
    page, per = _page(40)
    where, params = _audit_filters(request.args, g.staff)
    with db() as con:
        rows = con.execute(f'SELECT * FROM staff_audit WHERE {where} ORDER BY id DESC LIMIT %s OFFSET %s', (*params, per + 1, (page - 1) * per)).fetchall()
        total = con.execute(f'SELECT COUNT(*) AS n FROM staff_audit WHERE {where}', params).fetchone()['n']
        scope_sql, scope_args = _audit_scope(g.staff)
        base = 'WHERE TRUE ' + scope_sql
        months = con.execute(f"SELECT to_char(created_at AT TIME ZONE 'UTC','YYYY-MM') AS m, COUNT(*) AS n, COUNT(*) FILTER (WHERE impact) AS hi FROM staff_audit {base} GROUP BY 1 ORDER BY 1 DESC LIMIT 12", scope_args).fetchall()
        countries = con.execute(f"SELECT country, COUNT(*) AS n FROM staff_audit {base} AND country<>'' GROUP BY 1 ORDER BY 2 DESC", scope_args).fetchall()
        admins = con.execute(f"SELECT actor_id, MAX(actor_name) AS name, COUNT(*) AS n FROM staff_audit {base} AND actor_id IS NOT NULL GROUP BY 1 ORDER BY 3 DESC LIMIT 50", scope_args).fetchall()
    return jsonify(rows=[_audit_dict(r) for r in rows[:per]], has_more=len(rows) > per, page=page, total=total,
                   months=[{'month': r['m'], 'count': r['n'], 'high_impact': r['hi']} for r in months],
                   countries=[{'country': r['country'].upper(), 'count': r['n']} for r in countries],
                   admins=[{'id': r['actor_id'], 'name': r['name'], 'count': r['n']} for r in admins])


@bp.get('/api/staff/audit/<int:audit_id>')
@require_perm('overview.view')
def audit_one(audit_id):
    scope_sql, scope_args = _audit_scope(g.staff)
    with db() as con:
        row = con.execute(f'SELECT * FROM staff_audit WHERE id=%s {scope_sql}', (audit_id, *scope_args)).fetchone()
        if not row:
            return jsonify(error='Record not found.'), 404
        ok, bad = ss.verify_chain(con) if 'audit.view_all' in g.staff['perms'] else (True, None)
        reversible = False
        if row['case_id']:
            act = con.execute('SELECT status, kind FROM mod_actions WHERE id=%s', (row['case_id'],)).fetchone()
            reversible = bool(act and act['status'] == 'active' and row['action'] in ('product.hide', 'product.require_edits', 'product.remove', 'product.warn', 'trader.suspend'))
    return jsonify(record=_audit_dict(row, True), chain_ok=ok, reversible=reversible,
                   link={'product': 'case', 'trader': 'trader', 'staff': 'staff', 'dispute': 'disputes', 'payout': 'payouts'}.get(row['target_type'], ''))


@bp.get('/api/staff/feed')
@require_perm('overview.view')
def live_feed():
    """The newest actions first. ?since=<id> returns only newer lines (the page checks every few seconds)."""
    where, params = _audit_filters(request.args, g.staff)
    since = request.args.get('since', '')
    if since.isdigit():
        where += ' AND id > %s'; params.append(int(since))
    with db() as con:
        rows = con.execute(f'SELECT * FROM staff_audit WHERE {where} ORDER BY id DESC LIMIT 30', params).fetchall()
        today = con.execute("SELECT COUNT(*) AS n, COUNT(*) FILTER (WHERE impact) AS hi FROM staff_audit WHERE created_at > NOW() - INTERVAL '24 hours'").fetchone() if 'audit.view_all' in g.staff['perms'] else None
        appeals = con.execute("SELECT COUNT(*) AS n FROM mod_appeals WHERE status<>'decided'").fetchone()['n']
        invites = con.execute("SELECT COUNT(*) AS n FROM staff_invites WHERE used_at IS NULL AND revoked_at IS NULL AND expires_at > NOW()").fetchone()['n']
    return jsonify(rows=[_audit_dict(r) for r in rows], today=today['n'] if today else None, high_impact=today['hi'] if today else None, open_appeals=appeals, pending_invites=invites)


@bp.post('/api/staff/audit/export')
@require_perm('data.export')
def audit_export():
    data = json_body()
    where, params = _audit_filters(data.get('filters') or {}, g.staff)
    with db() as con:
        needed = ss.confirm(con, data)
        if needed:
            return needed
        rows = con.execute(f'SELECT * FROM staff_audit WHERE {where} ORDER BY id DESC LIMIT 5000', params).fetchall()
        ss.log(con, g.staff, 'audit.export', 'security', target_type='audit', target_label=f'{len(rows)} rows', impact=True)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(['id', 'when', 'admin', 'role', 'country', 'category', 'action', 'target', 'reason', 'case', 'ip'])
    for r in rows:
        safe = lambda v: ("'" + str(v)) if str(v)[:1] in '=+-@' else str(v)          # stop spreadsheet formulas
        w.writerow([r['id'], iso(r['created_at']), safe(r['actor_name']), r['actor_role'], r['country'], r['category'], r['action'], safe(r['target_label']), safe(r['reason']), r['case_id'] or '', r['ip']])
    return Response(out.getvalue(), mimetype='text/csv', headers={'Content-Disposition': 'attachment; filename=audit-log.csv'})


@bp.post('/api/staff/audit/<int:audit_id>/reverse')
@require_perm('overview.view')
def reverse_from_audit(audit_id):
    """Undo a moderation action (hidden product, suspension, warning) from the activity feed."""
    data = json_body()
    reason = moderation.reason_text(data.get('reason'), 10)
    if not reason:
        return jsonify(error='Write why you are reversing it (10+ characters).'), 400
    scope_sql, scope_args = _audit_scope(g.staff)
    with db() as con:
        rec = con.execute(f'SELECT * FROM staff_audit WHERE id=%s {scope_sql}', (audit_id, *scope_args)).fetchone()
        act = con.execute('SELECT * FROM mod_actions WHERE id=%s FOR UPDATE', (rec['case_id'],)).fetchone() if rec and rec['case_id'] else None
        if not act or act['status'] != 'active':
            return jsonify(error='There is nothing to reverse here.'), 404
        if not ss.can_see_country(g.staff, act['country']):
            return jsonify(error='This belongs to another country.'), 403
        needs = 'trader.suspend' if act['kind'] == 'suspension' else 'report.act'
        if needs not in g.staff['perms']:
            return jsonify(error='Your role cannot reverse this kind of action.', missing_permission=needs), 403
        if act['created_by'] != g.user['id'] and 'action.reverse_others' not in g.staff['perms']:
            return jsonify(error="Only the admin who took the action, or someone allowed to reverse others' actions, can reverse it.", missing_permission='action.reverse_others'), 403
        blocked = moderation.reverse_blocker(con, act)
        if blocked:
            return jsonify(error=blocked), 409
        needed = ss.confirm(con, data)
        if needed:
            return needed
        moderation.reverse_effect(con, act, g.user['id'], reason)
        moderation._tell_trader(con, act['trader_id'], 'A decision about your account was reversed', f"{moderation.KIND_LABEL.get(act['kind'], 'An action')} (case #{act['id']}) was reversed. {reason}")
        ss.log(con, g.staff, 'action.reversed', 'moderation', target_type='trader' if act['kind'] == 'suspension' else 'product', target_id=act['product_id'] or act['trader_id'],
               target_label=act['product_name'] or f"trader #{act['trader_id']}", reason=reason, case_id=act['id'], impact=True, country=act['country'])
    return jsonify(message='Action reversed. The trader was told.')


# ====================================================================================== product cases
@bp.get('/api/staff/reports')
@require_perm('report.view')
def reports_by_product():
    """One line per reported product (not per report) so the same listing is never judged twice."""
    status = request.args.get('status', 'open')
    cc_sql, cc_args = ss.country_clause(g.staff, 'u.country')
    having = {'open': "HAVING bool_or(r.status='open')", 'hidden': 'HAVING MAX(p.admin_hidden_at) IS NOT NULL', 'all': ''}.get(status, "HAVING bool_or(r.status='open')")
    with db() as con:
        rows = con.execute(f"""SELECT p.id AS product_id, p.name AS product_name, p.image, p.admin_hidden_at, p.deleted_at, u.id AS trader_id, u.store_name, u.username, u.country,
                                      COUNT(r.id)::int AS reports, COUNT(*) FILTER (WHERE r.status='open')::int AS open_reports,
                                      (array_agg(r.reason ORDER BY r.id DESC))[1] AS top_reason, MAX(r.created_at) AS last_report
                               FROM product_reports r JOIN products p ON p.id=r.product_id JOIN users u ON u.id=p.trader_id
                               WHERE TRUE {cc_sql} GROUP BY p.id, u.id {having} ORDER BY MAX(r.created_at) DESC LIMIT 100""", cc_args).fetchall()
    from routes.growth import REPORT_REASONS
    return jsonify(products=[{'product_id': r['product_id'], 'product': r['product_name'], 'image': r['image'], 'trader_id': r['trader_id'],
                              'trader': r['store_name'] or r['username'], 'country': r['country'].upper(), 'reports': r['reports'], 'open_reports': r['open_reports'],
                              'reason': REPORT_REASONS.get(r['top_reason'], r['top_reason']), 'last_report': iso(r['last_report']),
                              'state': 'removed' if r['deleted_at'] and r['admin_hidden_at'] else 'hidden' if r['admin_hidden_at'] else 'open' if r['open_reports'] else 'closed'} for r in rows])


def _product_in_scope(con, product_id):
    row = con.execute('SELECT p.*, u.store_name, u.username, u.country, u.id AS tid, u.suspended_at, u.is_verified, u.created_at AS trader_since FROM products p JOIN users u ON u.id=p.trader_id WHERE p.id=%s', (product_id,)).fetchone()
    if not row or not ss.can_see_country(g.staff, row['country']):
        return None
    return row


@bp.get('/api/staff/cases/product/<int:product_id>')
@require_perm('report.view')
def product_case(product_id):
    from routes.growth import REPORT_REASONS
    with db() as con:
        p = _product_in_scope(con, product_id)
        if not p:
            return jsonify(error='Product not found.'), 404
        reports = con.execute("""SELECT r.id, r.reason, r.details, r.status, r.resolution, r.created_at, u.first_name, u.last_name, u.username
                                 FROM product_reports r JOIN users u ON u.id=r.reporter_id WHERE r.product_id=%s ORDER BY r.id DESC""", (product_id,)).fetchall()
        history = con.execute('SELECT * FROM mod_actions WHERE trader_id=%s ORDER BY id DESC LIMIT 30', (p['tid'],)).fetchall()
        strikes = moderation.strike_count(con, p['tid'])
        products = con.execute('SELECT COUNT(*) AS n FROM products WHERE trader_id=%s AND deleted_at IS NULL', (p['tid'],)).fetchone()['n']
        hidden_by = con.execute('SELECT created_by FROM mod_actions WHERE id=%s', (p['admin_hidden_action'],)).fetchone() if p['admin_hidden_action'] else None
    images = [x for x in ([p['image']] + list(p['extra_images'] or [])) if x]
    return jsonify(product={'id': p['id'], 'name': p['name'], 'price': float(p['price']), 'stock': p['stock'], 'category': p['category'], 'description': p['description'][:1500],
                            'images': images, 'created_at': iso(p['created_at']), 'visible': bool(p['is_active']) and not p['is_paused'], 'admin_hidden': bool(p['admin_hidden_at']),
                            'removed': bool(p['deleted_at']), 'admin_hidden_by': hidden_by['created_by'] if hidden_by else None},
                   trader={'id': p['tid'], 'name': p['store_name'] or p['username'], 'country': p['country'].upper(), 'strikes': strikes, 'suspended': bool(p['suspended_at']),
                           'verified': p['is_verified'], 'since': iso(p['trader_since']), 'products': products},
                   reports=[{'id': r['id'], 'reason': r['reason'], 'label': REPORT_REASONS.get(r['reason'], r['reason']), 'details': r['details'], 'status': r['status'],
                             'resolution': r['resolution'], 'created_at': iso(r['created_at']), 'reporter': _short_name(r)} for r in reports],
                   history=[moderation.action_dict(a) for a in history])


@bp.get('/api/staff/reports/<int:report_id>')
@require_perm('report.view')
def report_detail(report_id):
    from routes.growth import REPORT_REASONS
    with db() as con:
        r = con.execute("""SELECT r.*, u.first_name, u.last_name, u.username, u.created_at AS member_since, p.name AS product_name, p.trader_id
                           FROM product_reports r JOIN users u ON u.id=r.reporter_id JOIN products p ON p.id=r.product_id WHERE r.id=%s""", (report_id,)).fetchone()
        if not r or not _product_in_scope(con, r['product_id']):
            return jsonify(error='Report not found.'), 404
        stats = con.execute("SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE status='resolved') AS upheld, COUNT(*) FILTER (WHERE status='dismissed') AS dismissed FROM product_reports WHERE reporter_id=%s", (r['reporter_id'],)).fetchone()
    return jsonify(report={'id': r['id'], 'product_id': r['product_id'], 'product': r['product_name'], 'reason': r['reason'], 'label': REPORT_REASONS.get(r['reason'], r['reason']),
                           'details': r['details'], 'status': r['status'], 'created_at': iso(r['created_at']), 'reporter': _short_name(r), 'reporter_since': iso(r['member_since']),
                           'reporter_total': stats['total'], 'reporter_upheld': stats['upheld'], 'reporter_dismissed': stats['dismissed']})


@bp.post('/api/staff/cases/product/<int:product_id>/action')
@require_perm('report.act')
def product_action(product_id):
    data = json_body()
    with db() as con:
        return moderation.act_on_product(con, g.staff, g.user, product_id, str(data.get('action', '')), data.get('reason'), data, strike=bool(data.get('strike')))


# ====================================================================================== traders
def _trader_row(con, trader_id):
    row = con.execute("SELECT * FROM users WHERE id=%s AND role='trader'", (trader_id,)).fetchone()
    return row if row and ss.can_see_country(g.staff, row['country']) else None


@bp.get('/api/staff/traders')
@require_perm('trader.view')
def staff_traders():
    term = like_term(request.args.get('q', '').strip())
    status = request.args.get('status', '')
    cc_sql, cc_args = ss.country_clause(g.staff, 'u.country')
    extra = ' AND u.suspended_at IS NOT NULL' if status == 'suspended' else ' AND u.suspended_at IS NULL' if status == 'active' else ''
    page, per = _page(30)
    with db() as con:
        rows = con.execute(f"""SELECT u.id, u.store_name, u.username, u.country, u.is_verified, u.suspended_at,
                                      (SELECT COUNT(*) FROM mod_actions m WHERE m.trader_id=u.id AND m.strike AND m.status='active')::int AS strikes,
                                      (SELECT COUNT(*) FROM products p WHERE p.trader_id=u.id AND p.deleted_at IS NULL)::int AS products
                               FROM users u WHERE u.role='trader' AND (u.store_name ILIKE %s OR u.username ILIKE %s OR u.email ILIKE %s) {cc_sql}{extra}
                               ORDER BY u.suspended_at IS NULL, u.store_name, u.id LIMIT %s OFFSET %s""", (term, term, term, *cc_args, per + 1, (page - 1) * per)).fetchall()
    return jsonify(has_more=len(rows) > per, traders=[{'id': r['id'], 'name': r['store_name'] or r['username'], 'country': r['country'].upper(), 'verified': r['is_verified'],
                                                      'suspended': bool(r['suspended_at']), 'strikes': r['strikes'], 'products': r['products']} for r in rows[:per]])


@bp.get('/api/staff/traders/<int:trader_id>')
@require_perm('trader.view')
def staff_trader(trader_id):
    with db() as con:
        t = _trader_row(con, trader_id)
        if not t:
            return jsonify(error='Trader not found.'), 404
        products = con.execute('SELECT COUNT(*) AS n FROM products WHERE trader_id=%s AND deleted_at IS NULL', (trader_id,)).fetchone()['n']
        hidden = con.execute('SELECT COUNT(*) AS n FROM products WHERE trader_id=%s AND admin_hidden_at IS NOT NULL AND deleted_at IS NULL', (trader_id,)).fetchone()['n']
        disputes = con.execute("SELECT COUNT(*) AS n FROM disputes d JOIN order_items oi ON oi.id=d.order_item_id JOIN products p ON p.id=oi.product_id WHERE p.trader_id=%s AND d.status='open'", (trader_id,)).fetchone()['n']
        orders = con.execute("SELECT COUNT(*) AS n FROM order_items oi JOIN products p ON p.id=oi.product_id WHERE p.trader_id=%s", (trader_id,)).fetchone()['n']
        history = con.execute('SELECT a.*, (SELECT COUNT(*) FROM mod_appeals x WHERE x.action_id=a.id) AS appeals FROM mod_actions a WHERE a.trader_id=%s ORDER BY a.id DESC LIMIT 40', (trader_id,)).fetchall()
        notices = con.execute("SELECT id, title, created_at, require_ack, (SELECT COUNT(*) FROM admin_notice_acks k WHERE k.notice_id=n.id AND k.user_id=%s) AS acked FROM admin_notices n WHERE audience='user' AND target_user_id=%s ORDER BY id DESC LIMIT 10", (trader_id, trader_id)).fetchall()
    see_contact = 'member.contact_view' in g.staff['perms'] or g.staff['kind'] in ('super', 'legacy')
    email = t['email'] if see_contact else re.sub(r'^(.).*(@.*)$', r'\1•••\2', t['email'])
    return jsonify(trader={'id': t['id'], 'name': t['store_name'] or t['username'], 'username': t['username'], 'email': email, 'country': t['country'].upper(), 'verified': t['is_verified'],
                           'joined': iso(t['created_at']), 'suspended': bool(t['suspended_at']), 'suspended_until': iso(t['suspended_until']), 'suspend_reason': t['suspend_reason'],
                           'products': products, 'products_hidden': hidden, 'open_disputes': disputes, 'orders': orders,
                           'strikes': sum(1 for h in history if h['strike'] and h['status'] == 'active')},
                   history=[{**moderation.action_dict(h), 'appeals': h['appeals']} for h in history],
                   notices=[{'id': n['id'], 'title': n['title'], 'created_at': iso(n['created_at']), 'require_ack': n['require_ack'], 'acked': bool(n['acked'])} for n in notices])


@bp.post('/api/staff/traders/<int:trader_id>/suspend')
@require_perm('trader.suspend')
def suspend(trader_id):
    data = json_body()
    reason = moderation.reason_text(data.get('reason'))
    if not reason:
        return jsonify(error='Write the reason (20+ characters). The trader will see it.'), 400
    until = None
    if data.get('until'):
        try:
            until = datetime.fromisoformat(str(data['until'])[:10]).replace(tzinfo=timezone.utc)
        except ValueError:
            return jsonify(error='Choose a valid end date.'), 400
        if until <= datetime.now(timezone.utc):
            return jsonify(error='The end date must be in the future.'), 400
    with db() as con:
        t = _trader_row(con, trader_id)
        if not t:
            return jsonify(error='Trader not found.'), 404
        return moderation.suspend_trader(con, g.staff, t, reason, until, data)


@bp.post('/api/staff/traders/<int:trader_id>/reactivate')
@require_perm('trader.suspend')
def reactivate(trader_id):
    data = json_body()
    reason = moderation.reason_text(data.get('reason'), 10)
    if not reason:
        return jsonify(error='Write a short reason (10+ characters).'), 400
    with db() as con:
        t = _trader_row(con, trader_id)
        if not t:
            return jsonify(error='Trader not found.'), 404
        return moderation.reactivate_trader(con, g.staff, t, reason, data)


@bp.post('/api/staff/traders/<int:trader_id>/force-logout')
@require_perm('trader.suspend')
def force_logout(trader_id):
    data = json_body()
    with db() as con:
        t = _trader_row(con, trader_id)
        if not t:
            return jsonify(error='Trader not found.'), 404
        needed = ss.confirm(con, data)
        if needed:
            return needed
        revoke_all_sessions(con, trader_id)
        ss.log(con, g.staff, 'trader.force_logout', 'member', target_type='trader', target_id=trader_id, target_label=t['store_name'] or t['username'], country=t['country'])
    return jsonify(message='Signed out of every device.')


# ====================================================================================== notices
@bp.post('/api/staff/notices')
@require_perm('notice.send')
def send_notice():
    data = json_body()
    audience = str(data.get('audience', ''))
    title, message = str(data.get('title', '')).strip(), str(data.get('message', '')).strip()
    if audience not in ('user', 'traders', 'buyers', 'everyone'):
        return jsonify(error='Choose who receives it.'), 400
    if not 3 <= len(title) <= 160 or not 10 <= len(message) <= 2000:
        return jsonify(error='Write a title (3+ characters) and a message (10+ characters).'), 400
    p = g.staff
    country = str(data.get('country') or (p['country'] or '')).lower()
    if audience != 'user' and p['country'] and country != p['country']:
        return jsonify(error='You can only send notices to your own country.'), 403
    if audience == 'everyone' and not country and 'notice.global' not in p['perms']:
        return jsonify(error='Sending to every country needs extra permission.', missing_permission='notice.global'), 403
    if audience != 'user' and not country and 'notice.global' not in p['perms']:
        return jsonify(error='Choose a country, or ask the super admin for the global notice permission.', missing_permission='notice.global'), 403
    target = data.get('user_id')
    with db() as con:
        if audience == 'user':
            row = con.execute('SELECT id, country, store_name, username FROM users WHERE id=%s', (target,)).fetchone() if isinstance(target, int) else None
            if not row or not ss.can_see_country(p, row['country']):
                return jsonify(error='Member not found.'), 404
            country = row['country']
        elif country and not con.execute('SELECT 1 FROM country_settings WHERE country=%s', (country,)).fetchone():
            return jsonify(error='Unknown country.'), 400
        needed = ss.confirm(con, data)
        if needed:
            return needed
        notice = con.execute('INSERT INTO admin_notices(audience, target_user_id, country, title, message, require_ack, important, created_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id',
                             (audience, target if audience == 'user' else None, country, title, message, bool(data.get('require_ack')), bool(data.get('important')), g.user['id'])).fetchone()
        if audience == 'user':
            recipients = 1
            escrow_service.notify(con, target, title, message[:300], 'notices')
        else:
            role_sql = {'traders': "AND role='trader'", 'buyers': "AND role='buyer'", 'everyone': ''}[audience]
            cc_sql = 'AND country=%s' if country else ''
            recipients = con.execute(f"INSERT INTO notifications(user_id, title, body, link) SELECT id, %s, %s, 'notices' FROM users WHERE TRUE {role_sql} {cc_sql}",
                                     (title, message[:300], *([country] if country else []))).rowcount
        con.execute('UPDATE admin_notices SET recipients=%s WHERE id=%s', (recipients, notice['id']))
        ss.log(con, p, 'notice.send', 'member', target_type='notice', target_id=notice['id'], target_label=title, reason=message[:200], country=country,
               impact=audience == 'everyone' or recipients > 500, after={'audience': audience, 'recipients': recipients})
    return jsonify(message=f'Notice sent to {recipients} member{"" if recipients == 1 else "s"}.', recipients=recipients)


@bp.get('/api/staff/notices')
@require_perm('notice.send')
def list_notices():
    cc_sql, cc_args = ss.country_clause(g.staff, 'country')
    with db() as con:
        rows = con.execute(f"SELECT n.*, (SELECT COUNT(*) FROM admin_notice_acks a WHERE a.notice_id=n.id) AS acks FROM admin_notices n WHERE TRUE {cc_sql} ORDER BY id DESC LIMIT 50", cc_args).fetchall()
    return jsonify(notices=[{'id': r['id'], 'audience': r['audience'], 'country': r['country'].upper(), 'title': r['title'], 'recipients': r['recipients'], 'require_ack': r['require_ack'],
                             'acks': r['acks'], 'created_at': iso(r['created_at'])} for r in rows])


@bp.get('/api/staff/notices/<int:notice_id>')
@require_perm('notice.send')
def notice_detail(notice_id):
    cc_sql, cc_args = ss.country_clause(g.staff, 'n.country')
    with db() as con:
        n = con.execute(f"""SELECT n.*, COALESCE(NULLIF(TRIM(CONCAT(s.first_name,' ',s.last_name)),''), s.username) AS sender,
                                   t.username AS target_username, COALESCE(t.store_name, t.username) AS target_name
                            FROM admin_notices n LEFT JOIN users s ON s.id=n.created_by LEFT JOIN users t ON t.id=n.target_user_id
                            WHERE n.id=%s {cc_sql}""", (notice_id, *cc_args)).fetchone()
        if not n:
            return jsonify(error='Notice not found.'), 404
        acks = con.execute("""SELECT COALESCE(u.store_name, u.username) AS name, a.acked_at FROM admin_notice_acks a JOIN users u ON u.id=a.user_id
                              WHERE a.notice_id=%s ORDER BY a.acked_at DESC LIMIT 50""", (notice_id,)).fetchall()
    return jsonify(notice={'id': n['id'], 'audience': n['audience'], 'country': n['country'].upper(), 'title': n['title'], 'message': n['message'], 'require_ack': n['require_ack'],
                           'important': n['important'], 'recipients': n['recipients'], 'sender': n['sender'], 'target': n['target_name'] if n['audience'] == 'user' else None,
                           'created_at': iso(n['created_at']), 'acks': [{'name': a['name'], 'at': iso(a['acked_at'])} for a in acks]})


# ---- what a member sees
def _my_notices(con, user, only_pending=False):
    rows = con.execute("""SELECT n.id, n.title, n.message, n.require_ack, n.important, n.created_at, (a.user_id IS NOT NULL) AS acked
                          FROM admin_notices n LEFT JOIN admin_notice_acks a ON a.notice_id=n.id AND a.user_id=%s
                          WHERE (n.audience='user' AND n.target_user_id=%s OR n.audience='everyone' OR n.audience=%s)
                            AND (n.country='' OR n.country=(SELECT country FROM users WHERE id=%s))
                          ORDER BY n.id DESC LIMIT 30""", (user['id'], user['id'], 'traders' if user['role'] == 'trader' else 'buyers', user['id'])).fetchall()
    return [r for r in rows if not only_pending or (r['require_ack'] and not r['acked'])]


@bp.get('/api/me/notices')
@require_login
def my_notices():
    with db() as con:
        rows = _my_notices(con, g.user)
    return jsonify(notices=[{'id': r['id'], 'title': r['title'], 'message': r['message'], 'require_ack': r['require_ack'], 'important': r['important'],
                             'acked': bool(r['acked']), 'created_at': iso(r['created_at'])} for r in rows])


@bp.post('/api/me/notices/<int:notice_id>/ack')
@require_login
def ack_notice(notice_id):
    with db() as con:
        if not any(r['id'] == notice_id for r in _my_notices(con, g.user)):
            return jsonify(error='Notice not found.'), 404
        con.execute('INSERT INTO admin_notice_acks(notice_id, user_id) VALUES(%s,%s) ON CONFLICT DO NOTHING', (notice_id, g.user['id']))
    return jsonify(message='Thank you.')


# ====================================================================================== appeals
def _appeal_row_dict(r, detail=False):
    overdue = r['status'] != 'decided' and r['due_at'] < datetime.now(timezone.utc)
    out = {'id': r['id'], 'level': r['level'], 'action_id': r['action_id'], 'status': r['status'], 'outcome': r['outcome'], 'overdue': overdue, 'due_at': iso(r['due_at']),
           'created_at': iso(r['created_at']), 'trader': r.get('trader_name', ''), 'kind': r.get('kind_label', ''), 'country': r['country'].upper()}
    if detail:
        out.update(statement=r['statement'], evidence=r['evidence'], contact_pref=r['contact_pref'], decision_reason=r['decision_reason'], decided_at=iso(r['decided_at']))
    return out


def _clean_evidence(raw):
    out = []
    for url in (raw or [])[:5]:
        if not isinstance(url, str) or len(url) > 500:
            return None
        if not re.match(r'^https://', url):
            return None
        out.append(url)
    return out


@bp.get('/api/trader/moderation')
@require_role('trader')
def trader_moderation():
    """Everything the trader needs to understand and appeal a decision."""
    with db() as con:
        actions = con.execute("""SELECT a.*, (SELECT json_build_object('id', x.id, 'level', x.level, 'status', x.status, 'outcome', x.outcome, 'reason', x.decision_reason, 'due_at', x.due_at)
                                              FROM mod_appeals x WHERE x.action_id=a.id ORDER BY x.level DESC LIMIT 1) AS appeal
                                 FROM mod_actions a WHERE a.trader_id=%s ORDER BY a.id DESC LIMIT 40""", (g.user['id'],)).fetchall()
        notices = _my_notices(con, g.user)
    now = datetime.now(timezone.utc)
    return jsonify(suspended=bool(g.user.get('suspended_at')), suspend_reason=g.user.get('suspend_reason', ''), strikes=sum(1 for a in actions if a['strike'] and a['status'] == 'active'),
                   actions=[{**moderation.action_dict(a), 'appeal': a['appeal'],
                             'can_appeal': a['kind'] in moderation.APPEALABLE and a['status'] == 'active' and not a['appeal'] and now - a['created_at'] < timedelta(days=ss.APPEAL_DAYS),
                             'days_left': max(0, ss.APPEAL_DAYS - (now - a['created_at']).days)} for a in actions],
                   notices=[{'id': n['id'], 'title': n['title'], 'message': n['message'], 'require_ack': n['require_ack'], 'acked': bool(n['acked']), 'created_at': iso(n['created_at'])} for n in notices[:10]])


@bp.post('/api/trader/appeals')
@require_role('trader')
def file_appeal():
    if too_many_requests(f'appeal:{g.user["id"]}', 6, 3600):
        return _too_many()
    data = json_body()
    statement = ' '.join(str(data.get('statement', '')).split())
    evidence = _clean_evidence(data.get('evidence'))
    contact = 'email' if data.get('contact_pref') == 'email' else 'app'
    if not 50 <= len(statement) <= 1500:
        return jsonify(error='Your statement must be between 50 and 1,500 characters.'), 400
    if evidence is None:
        return jsonify(error='Evidence must be up to 5 secure (https) picture or document links.'), 400
    if not data.get('confirm'):
        return jsonify(error='Please confirm the information is true.'), 400
    with db() as con:
        action = con.execute('SELECT * FROM mod_actions WHERE id=%s AND trader_id=%s FOR UPDATE', (data.get('action_id') if isinstance(data.get('action_id'), int) else 0, g.user['id'])).fetchone()
        if not action or action['kind'] not in moderation.APPEALABLE or action['status'] != 'active':
            return jsonify(error='This decision cannot be appealed.'), 404
        if datetime.now(timezone.utc) - action['created_at'] > timedelta(days=ss.APPEAL_DAYS):
            return jsonify(error=f'The {ss.APPEAL_DAYS}-day appeal window has closed.'), 400
        if con.execute('SELECT 1 FROM mod_appeals WHERE action_id=%s', (action['id'],)).fetchone():
            return jsonify(error='You already appealed this decision.'), 409
        due = datetime.now(timezone.utc) + timedelta(hours=ss.APPEAL_REPLY_HOURS)
        appeal = con.execute('INSERT INTO mod_appeals(action_id, trader_id, statement, evidence, contact_pref, country, due_at) VALUES(%s,%s,%s,%s::jsonb,%s,%s,%s) RETURNING id',
                             (action['id'], g.user['id'], statement, __import__('json').dumps(evidence), contact, action['country'], due)).fetchone()
        for admin_id in {r['user_id'] for r in con.execute("SELECT user_id FROM staff_members WHERE status='active' AND role='lead' AND country=%s", (action['country'],))} | ({config.SUPER_ADMIN_ID} if config.SUPER_ADMIN_ID else set()):
            escrow_service.notify(con, admin_id, 'A new appeal needs review', f"Appeal #{appeal['id']} against case #{action['id']}. Reply within {ss.APPEAL_REPLY_HOURS} hours.", 'admin')
        ss.log(con, None, 'appeal.filed', 'moderation', target_type='appeal', target_id=appeal['id'], target_label=f"Case #{action['id']}", case_id=action['id'], country=action['country'],
               actor_override={'id': g.user['id'], 'name': f"{g.user['first_name']} {g.user['last_name']}".strip(), 'role': 'trader', 'country': action['country']})
    return jsonify(message=f'Appeal #{appeal["id"]} submitted. You will hear back within {ss.APPEAL_REPLY_HOURS} hours.', appeal_id=appeal['id'])


@bp.post('/api/trader/appeals/<int:appeal_id>/escalate')
@require_role('trader')
def escalate_appeal(appeal_id):
    """After a decision that upheld the action, the trader may ask the super admin for a final review (once)."""
    data = json_body()
    statement = ' '.join(str(data.get('statement', '')).split())
    if not 20 <= len(statement) <= 1500:
        return jsonify(error='Explain what you want reviewed again (20–1,500 characters).'), 400
    with db() as con:
        first = con.execute("SELECT * FROM mod_appeals WHERE id=%s AND trader_id=%s AND level=1 AND status='decided' AND outcome='upheld'", (appeal_id, g.user['id'])).fetchone()
        if not first:
            return jsonify(error='Only an appeal that was decided against you can be escalated.'), 404
        if con.execute('SELECT 1 FROM mod_appeals WHERE action_id=%s AND level=2', (first['action_id'],)).fetchone():
            return jsonify(error='You already asked for a final review.'), 409
        due = datetime.now(timezone.utc) + timedelta(hours=ss.APPEAL_REPLY_HOURS)
        row = con.execute("INSERT INTO mod_appeals(action_id, trader_id, level, statement, evidence, contact_pref, country, due_at) VALUES(%s,%s,2,%s,%s,%s,%s,%s) RETURNING id",
                          (first['action_id'], g.user['id'], statement, first['evidence'], first['contact_pref'], first['country'], due)).fetchone()
        if config.SUPER_ADMIN_ID:
            escrow_service.notify(con, config.SUPER_ADMIN_ID, 'An appeal was escalated to you', f"Appeal #{row['id']} needs a final decision.", 'admin')
    return jsonify(message='Sent to the super admin for a final decision.', appeal_id=row['id'])


@bp.get('/api/staff/appeals')
@require_perm('appeal.review')
def list_appeals():
    status = request.args.get('status', 'open')
    cc_sql, cc_args = ss.country_clause(g.staff, 'a.country')
    cond = "AND a.status<>'decided'" if status == 'open' else "AND a.status='decided'" if status == 'decided' else ''
    with db() as con:
        rows = con.execute(f"""SELECT a.*, COALESCE(NULLIF(u.store_name,''), u.username) AS trader_name, m.kind
                               FROM mod_appeals a JOIN users u ON u.id=a.trader_id JOIN mod_actions m ON m.id=a.action_id
                               WHERE TRUE {cc_sql} {cond} ORDER BY a.status='decided', a.due_at LIMIT 100""", cc_args).fetchall()
    return jsonify(appeals=[_appeal_row_dict({**r, 'kind_label': moderation.KIND_LABEL.get(r['kind'], r['kind'])}) for r in rows])


@bp.get('/api/staff/appeals/<int:appeal_id>')
@require_perm('appeal.review')
def appeal_detail(appeal_id):
    with db() as con:
        r = con.execute("""SELECT a.*, COALESCE(NULLIF(u.store_name,''), u.username) AS trader_name FROM mod_appeals a JOIN users u ON u.id=a.trader_id WHERE a.id=%s""", (appeal_id,)).fetchone()
        if not r or not ss.can_see_country(g.staff, r['country']):
            return jsonify(error='Appeal not found.'), 404
        action = con.execute('SELECT m.*, (SELECT COALESCE(NULLIF(x.store_name, \'\'), x.username) FROM users x WHERE x.id=m.created_by) AS by_name FROM mod_actions m WHERE m.id=%s', (r['action_id'],)).fetchone()
        if r['status'] == 'submitted':
            con.execute("UPDATE mod_appeals SET status='under_review' WHERE id=%s AND status='submitted'", (appeal_id,))
    own = action['created_by'] == g.user['id']
    return jsonify(appeal=_appeal_row_dict({**r, 'kind_label': moderation.KIND_LABEL.get(action['kind'], action['kind'])}, True),
                   action={**moderation.action_dict(action), 'by': action['by_name']},
                   can_decide=(not own or g.staff['kind'] == 'super') and (r['level'] == 1 or g.staff['kind'] == 'super'),
                   note='You took the original action, so another admin must decide this appeal.' if own and g.staff['kind'] != 'super' else '')


@bp.post('/api/staff/appeals/<int:appeal_id>/decide')
@require_perm('appeal.review')
def decide_appeal(appeal_id):
    data = json_body()
    outcome = str(data.get('outcome', ''))
    reason = moderation.reason_text(data.get('reason'))
    if outcome not in ('upheld', 'reversed', 'partly_reversed'):
        return jsonify(error='Choose upheld, reversed or partly reversed.'), 400
    if not reason:
        return jsonify(error='Write the decision for the trader (20+ characters).'), 400
    with db() as con:
        a = con.execute('SELECT * FROM mod_appeals WHERE id=%s FOR UPDATE', (appeal_id,)).fetchone()
        if not a or not ss.can_see_country(g.staff, a['country']):
            return jsonify(error='Appeal not found.'), 404
        if a['status'] == 'decided':
            return jsonify(error='This appeal was already decided.'), 409
        action = con.execute('SELECT * FROM mod_actions WHERE id=%s FOR UPDATE', (a['action_id'],)).fetchone()
        if a['level'] == 2 and g.staff['kind'] != 'super':
            return jsonify(error='A final review is decided by the super admin.'), 403
        if action['created_by'] == g.user['id'] and g.staff['kind'] != 'super':
            return jsonify(error='You took the original action, so another admin must decide this appeal.'), 403
        blocked = moderation.reverse_blocker(con, action) if outcome in ('reversed', 'partly_reversed') else None
        if blocked:
            return jsonify(error=blocked + ' Choose "upheld", or restore it another way.'), 409
        needed = ss.confirm(con, data)
        if needed:
            return needed
        if outcome in ('reversed', 'partly_reversed') and action['status'] == 'active':
            keep_strike = outcome == 'partly_reversed'
            moderation.reverse_effect(con, action, g.user['id'], f'Appeal #{appeal_id}: {reason}')
            if keep_strike:                                              # product / shop returns, the record on file stays
                con.execute("UPDATE mod_actions SET status='active', strike=%s WHERE id=%s", (action['strike'], action['id']))
        con.execute("UPDATE mod_appeals SET status='decided', outcome=%s, decision_reason=%s, reviewer_id=%s, decided_at=NOW() WHERE id=%s", (outcome, reason, g.user['id'], appeal_id))
        label = {'upheld': 'upheld (the decision stands)', 'reversed': 'reversed', 'partly_reversed': 'partly reversed'}[outcome]
        escrow_service.notify(con, a['trader_id'], f'Your appeal was {label.split(" (")[0]}', f'Appeal #{appeal_id}: {reason}', 'trader-dashboard')
        ss.log(con, g.staff, f'appeal.{outcome}', 'moderation', target_type='appeal', target_id=appeal_id, target_label=f"Case #{action['id']}", reason=reason, case_id=action['id'],
               impact=outcome != 'upheld', country=a['country'])
    return jsonify(message=f'Appeal {label}. The trader was notified.')
