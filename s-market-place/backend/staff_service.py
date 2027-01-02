"""Staff system: who is an admin, what they may do, in which country, the 6-digit action PIN and the chained audit log.

Three kinds of admin:
  super  - exactly one account (SUPER_ADMIN). Can do everything and manage the staff.
  legacy - accounts still listed in ADMIN_USER_IDS. They keep working as before (every country, all tools except staff management)
           until the super admin turns them into proper staff members.
  staff  - invited admins with a role (moderator / support / finance / lead) and ONE country, plus optional extra permissions
           that only the super admin can give (and take back).
"""
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone

from flask import has_request_context, request
from werkzeug.security import check_password_hash, generate_password_hash

import config
from database import db

# ------------------------------------------------------------------------------------------------ permissions
PERMISSIONS = {
    'overview.view': 'See the admin overview',
    'report.view': 'See product reports and cases',
    'report.act': 'Warn, hide, unhide or dismiss reported products',
    'product.remove': 'Remove a product permanently',
    'trader.view': 'See traders and their history',
    'trader.suspend': 'Suspend and reactivate trader accounts',
    'trader.verify': 'Give or remove the Verified badge',
    'notice.send': 'Send notices to traders or buyers of the country',
    'notice.global': 'Send notices to every country',
    'appeal.review': 'Decide appeals',
    'appeal.review_foreign': 'Decide appeals from other countries',
    'action.reverse_others': 'Reverse actions taken by other admins',
    'dispute.manage': 'Handle order disputes',
    'payout.manage': 'Pay or reject payout requests',
    'payout.high': 'Approve payouts above the high-value limit',
    'payout.limits': 'Set the automatic payout limits of the country',
    'plan.manage': 'Manage subscription plans and trader subscriptions',
    'chat.moderate': 'Moderate chats and support conversations',
    'delivery.manage': 'Manage deliveries and shipments',
    'member.contact_view': 'See full contact details of members',
    'data.export': 'Export member data and the audit log',
    'audit.view_country': 'See the audit log of the country',
    'corridor.view': 'See cross-border selling requests for the country',
    'corridor.decide': 'Approve, decline, pause or revoke cross-border selling into the country',
    'rates.manage': 'Set the cross-border delivery prices into the country',
    'ai.manage': 'Switch the AI image studio on or off and set its limits',
    'community.manage': 'Approve or decline requests to join more than two communities',
}
# only the super admin has these and they can never be granted
SUPER_ONLY = {'staff.manage', 'audit.view_all'}
GRANTABLE = set(PERMISSIONS)

ROLE_PERMS = {
    'moderator': {'overview.view', 'report.view', 'report.act', 'trader.view', 'notice.send', 'corridor.view'},
    'support': {'overview.view', 'trader.view', 'dispute.manage', 'chat.moderate', 'delivery.manage', 'notice.send', 'corridor.view'},
    'finance': {'overview.view', 'trader.view', 'payout.manage', 'plan.manage', 'dispute.manage', 'corridor.view', 'rates.manage'},
    'lead': {'overview.view', 'report.view', 'report.act', 'product.remove', 'trader.view', 'trader.suspend', 'trader.verify', 'notice.send',
             'appeal.review', 'dispute.manage', 'chat.moderate', 'delivery.manage', 'audit.view_country', 'action.reverse_others',
             'corridor.view', 'corridor.decide', 'rates.manage', 'community.manage', 'payout.limits'},
}
ROLE_LABELS = {'moderator': 'Moderator', 'support': 'Support', 'finance': 'Finance', 'lead': 'Lead'}
LEGACY_PERMS = set(PERMISSIONS) | {'audit.view_country'}          # older admins keep every working tool, but not staff management
HIGH_PAYOUT_LIMIT = 500_000                                         # naira; finance staff need 'payout.high' above this
APPEAL_DAYS = 7
APPEAL_REPLY_HOURS = 72
PIN_FAILS_BEFORE_LOCK = 5
PIN_LOCK_MINUTES = 30
_PIN_BAD = {'123456', '654321', '000000', '111111', '222222', '333333', '444444', '555555', '666666', '777777', '888888', '999999',
            '123123', '121212', '112233', '696969', '123321', '101010', '202020', '520520', '159753'}


def _now():
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------------------------------------ who is an admin
def super_id():
    return config.SUPER_ADMIN_ID


def _staff_row(con, user_id):
    return con.execute("SELECT s.*, u.first_name, u.last_name, u.username FROM staff_members s JOIN users u ON u.id=s.user_id "
                       "WHERE s.user_id=%s", (user_id,)).fetchone()


def is_admin_id(user_id):
    """True for the super admin, older admins and ACTIVE staff members."""
    if not isinstance(user_id, int):
        return False
    if user_id in config.ADMIN_USER_IDS or user_id == config.SUPER_ADMIN_ID:
        return True
    with db() as con:
        return bool(con.execute("SELECT 1 FROM staff_members WHERE user_id=%s AND status='active'", (user_id,)).fetchone())


def admin_ids(con=None):
    """Everyone who should hear about admin matters: super admin, older admins and active leads."""
    ids = set(config.ADMIN_USER_IDS)
    if config.SUPER_ADMIN_ID:
        ids.add(config.SUPER_ADMIN_ID)

    def collect(c):
        for r in c.execute("SELECT user_id FROM staff_members WHERE status='active' AND role='lead'"):
            ids.add(r['user_id'])
    if con is not None:
        collect(con)
    else:
        with db() as c:
            collect(c)
    return sorted(ids)


def principal(user):
    """Who the signed-in admin is and what they may do:
    {kind, role, country, perms, extras, name} - or None when they are not (or no longer) an admin."""
    uid = user['id']
    name = f"{user.get('first_name', '')} {user.get('last_name', '')}".strip() or user.get('username', '')
    if uid == config.SUPER_ADMIN_ID:
        return {'id': uid, 'kind': 'super', 'role': 'super', 'country': None, 'name': name, 'extras': [],
                'perms': set(PERMISSIONS) | SUPER_ONLY}
    with db() as con:
        row = _staff_row(con, uid)
        if row:
            if row['status'] != 'active':
                return None
            grants = con.execute("SELECT id, permission, expires_at FROM staff_grants WHERE user_id=%s AND revoked_at IS NULL "
                                 "AND (expires_at IS NULL OR expires_at > NOW())", (uid,)).fetchall()
            extras = sorted({g['permission'] for g in grants if g['permission'] in GRANTABLE})
            return {'id': uid, 'kind': 'staff', 'role': row['role'], 'country': row['country'], 'name': name, 'extras': extras,
                    'perms': ROLE_PERMS[row['role']] | set(extras)}
    if uid in config.ADMIN_USER_IDS:
        return {'id': uid, 'kind': 'legacy', 'role': 'legacy', 'country': None, 'name': name, 'extras': [], 'perms': set(LEGACY_PERMS)}
    return None


def can_see_country(p, country):
    """Super admin and older admins see every country; staff only their own."""
    return p['country'] is None or str(country or '').lower() == str(p['country']).lower()


def country_clause(p, column):
    """('AND col = %s', [country]) for staff, ('', []) for those who see everything."""
    if p['country'] is None:
        return '', []
    return f'AND {column} = %s', [p['country']]


# ------------------------------------------------------------------------------------------------ the action PIN
def pin_problem(pin):
    pin = str(pin or '')
    if not re.fullmatch(r'\d{6}', pin):
        return 'The PIN must be exactly 6 digits.'
    if pin in _PIN_BAD or len(set(pin)) <= 2 or pin in '01234567890123456789' or pin in '98765432109876543210':
        return 'That PIN is too easy to guess. Avoid repeated or sequential digits.'
    return None


def _pin_secret(user_id, pin):
    return f'{config.SECRET_KEY}:staff-pin:{user_id}:{pin}'


def set_pin(con, user_id, pin):
    con.execute("INSERT INTO staff_pins(user_id, pin_hash, set_at, failed, locked_until) VALUES(%s,%s,NOW(),0,NULL) "
                "ON CONFLICT (user_id) DO UPDATE SET pin_hash=EXCLUDED.pin_hash, set_at=NOW(), failed=0, locked_until=NULL",
                (user_id, generate_password_hash(_pin_secret(user_id, pin))))


def has_pin(con, user_id):
    return bool(con.execute('SELECT 1 FROM staff_pins WHERE user_id=%s', (user_id,)).fetchone())


def check_pin(con, user_id, pin):
    """None when the PIN is right, otherwise (message, http_status). Five wrong tries lock it for 30 minutes and warn the super admin."""
    row = con.execute('SELECT * FROM staff_pins WHERE user_id=%s', (user_id,)).fetchone()
    if not row:
        return 'Set your 6-digit action PIN first (My security).', 428
    if row['locked_until'] and row['locked_until'] > _now():
        minutes = int((row['locked_until'] - _now()).total_seconds() // 60) + 1
        return f'Your PIN is locked for {minutes} more minute{"" if minutes == 1 else "s"}.', 423
    if re.fullmatch(r'\d{6}', str(pin or '')) and check_password_hash(row['pin_hash'], _pin_secret(user_id, pin)):
        if row['failed']:
            con.execute('UPDATE staff_pins SET failed=0 WHERE user_id=%s', (user_id,))
        return None
    failed = row['failed'] + 1
    if failed >= PIN_FAILS_BEFORE_LOCK:
        con.execute("UPDATE staff_pins SET failed=0, locked_until=NOW() + make_interval(mins => %s) WHERE user_id=%s", (PIN_LOCK_MINUTES, user_id))
        import escrow_service
        who = con.execute('SELECT first_name, last_name FROM users WHERE id=%s', (user_id,)).fetchone()
        label = f"{who['first_name']} {who['last_name']}".strip() if who else f'#{user_id}'
        if config.SUPER_ADMIN_ID and config.SUPER_ADMIN_ID != user_id:
            escrow_service.notify(con, config.SUPER_ADMIN_ID, 'An admin PIN was locked', f'{label} entered a wrong action PIN {PIN_FAILS_BEFORE_LOCK} times.', 'admin')
        log(con, None, 'pin.locked', 'security', target_type='staff', target_id=user_id, target_label=label, impact=True,
            reason='Too many wrong PIN attempts', actor_override={'id': user_id, 'name': label, 'role': '', 'country': ''})
        return f'Wrong PIN. It is now locked for {PIN_LOCK_MINUTES} minutes.', 423
    con.execute('UPDATE staff_pins SET failed=%s WHERE user_id=%s', (failed, user_id))
    return f'Wrong PIN. {PIN_FAILS_BEFORE_LOCK - failed} tries left.', 403


def check_password(con, user_id, password):
    row = con.execute('SELECT password_hash FROM users WHERE id=%s', (user_id,)).fetchone()
    return bool(row and password and check_password_hash(row['password_hash'], str(password)))


# ------------------------------------------------------------------------------------------------ the chained audit log
_LOCK = 7_140_001


def _canonical(values):
    return json.dumps(values, sort_keys=True, separators=(',', ':'), default=str)


def _digest(prev, values):
    return hashlib.sha256((prev + _canonical(values)).encode()).hexdigest()


def _device():
    if not has_request_context():
        return '', ''
    ip = request.remote_addr or ''
    agent = request.headers.get('User-Agent', '')[:160]
    return ip[:60], agent


def log(con, p, action, category, *, target_type='', target_id=None, target_label='', reason='', before=None, after=None,
        case_id=None, impact=False, country='', actor_override=None):
    """Write one line to the audit log. Every line carries the hash of the line before it, so nothing can be edited or removed quietly."""
    actor = actor_override or (p and {'id': p['id'], 'name': p['name'], 'role': p['role'], 'country': p['country'] or ''}) or {'id': None, 'name': 'System', 'role': '', 'country': ''}
    ip, device = _device()
    con.execute('SELECT pg_advisory_xact_lock(%s)', (_LOCK,))
    last = con.execute('SELECT hash FROM staff_audit ORDER BY id DESC LIMIT 1').fetchone()
    prev = last['hash'] if last else '0' * 64
    created = _now().replace(microsecond=0)
    fields = dict(actor_id=actor['id'], actor_name=actor['name'], actor_role=actor['role'], country=(country or actor['country'] or '')[:2].lower(),
                  category=category, action=action, impact=bool(impact), target_type=target_type, target_id=target_id,
                  target_label=str(target_label)[:160], reason=str(reason)[:600], before=before, after=after, case_id=case_id,
                  ip=ip, device=device, created=created.isoformat())
    digest = _digest(prev, fields)
    row = con.execute(
        'INSERT INTO staff_audit(actor_id, actor_name, actor_role, country, category, action, impact, target_type, target_id, target_label, reason,'
        ' before, after, case_id, ip, device, prev_hash, hash, created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s,%s,%s,%s) RETURNING id',
        (fields['actor_id'], fields['actor_name'], fields['actor_role'], fields['country'], category, action, fields['impact'], target_type, target_id,
         fields['target_label'], fields['reason'], json.dumps(before) if before is not None else None, json.dumps(after) if after is not None else None,
         case_id, ip, device, prev, digest, created)).fetchone()
    return row['id']


def verify_chain(con):
    """Walk the whole log; return (ok, first_bad_id)."""
    prev = '0' * 64
    for r in con.execute('SELECT * FROM staff_audit ORDER BY id'):
        fields = dict(actor_id=r['actor_id'], actor_name=r['actor_name'], actor_role=r['actor_role'], country=r['country'], category=r['category'],
                      action=r['action'], impact=r['impact'], target_type=r['target_type'], target_id=r['target_id'], target_label=r['target_label'],
                      reason=r['reason'], before=r['before'], after=r['after'], case_id=r['case_id'], ip=r['ip'], device=r['device'],
                      created=r['created_at'].astimezone(timezone.utc).isoformat())
        if r['prev_hash'] != prev or r['hash'] != _digest(prev, fields):
            return False, r['id']
        prev = r['hash']
    return True, None


# ------------------------------------------------------------------------------------------------ seats
def seat_count(con, country):
    active = con.execute("SELECT COUNT(*) AS n FROM staff_members WHERE country=%s AND status='active'", (country,)).fetchone()['n']
    pending = con.execute("SELECT COUNT(*) AS n FROM staff_invites WHERE country=%s AND used_at IS NULL AND revoked_at IS NULL AND expires_at > NOW()", (country,)).fetchone()['n']
    return active + pending


def country_limit(con, country):
    row = con.execute('SELECT admin_limit, launched FROM country_settings WHERE country=%s', (country,)).fetchone()
    return (row['admin_limit'] if row else None), (row['launched'] if row else False)


# ------------------------------------------------------------------------------------------------ the PIN prompt for sensitive changes
def confirm(con, data, *, password=False):
    """Sensitive changes need the admin's 6-digit PIN (and, for the biggest ones, their password) in the request body.
    Returns None when confirmed, else a ready (response, status) to return. The browser asks the person and retries."""
    from flask import g, jsonify
    uid = g.user['id']
    if not has_pin(con, uid):
        return jsonify(error='Set your 6-digit action PIN first (My security).', pin_required=True, pin_not_set=True), 428
    if not str((data or {}).get('pin') or '').strip() or (password and not str((data or {}).get('password') or '')):
        return jsonify(error='Enter your 6-digit PIN' + (' and your password' if password else '') + ' to confirm.', pin_required=True, password_required=password), 428
    err = check_pin(con, uid, str(data.get('pin')).strip())
    if err:
        return jsonify(error=err[0], pin_required=True, pin_error=True, password_required=password), err[1]
    if password and not check_password(con, uid, (data or {}).get('password')):
        return jsonify(error='Your password is not correct.', pin_required=True, password_error=True, password_required=True), 403
    return None
