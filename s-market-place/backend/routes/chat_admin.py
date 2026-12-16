"""Admin side of the chat: support inbox (the About-tab chat), moderation, audit log and analytics.

Privacy rule: an admin can read a members' private chat ONLY through a report or a spam flag, or in the support inbox
(which is a chat with the team). Every such view is written to the audit log.
"""
import re

from flask import Blueprint, g, jsonify, request

import chat_service as cs
import escrow_service
from auth import require_perm
from database import db
from helpers import int_arg, iso, like_term

bp = Blueprint('chat_admin', __name__)


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _err(message, status=400):
    return jsonify(error=message), status


# ============================================================================= support inbox
def _sender_details(con, user_id):
    """Who is writing: name, contact details, how long they have been a member, and a few facts that help answer them."""
    u = con.execute('SELECT id, username, first_name, last_name, email, phone, role, store_name, is_verified, created_at FROM users WHERE id=%s', (user_id,)).fetchone()
    if not u:
        return None
    orders = con.execute("SELECT COUNT(*)::int AS n FROM orders WHERE buyer_id=%s AND status='Paid'", (user_id,)).fetchone()['n']
    seen = con.execute('SELECT last_seen FROM chat_presence WHERE user_id=%s', (user_id,)).fetchone()
    ban = cs.active_restriction(con, user_id)
    return {'id': u['id'], 'username': u['username'], 'name': f"{u['first_name']} {u['last_name'] or ''}".strip(), 'email': u['email'], 'phone': u['phone'],
            'role': u['role'], 'store_name': u['store_name'], 'is_verified': bool(u['is_verified']), 'joined': iso(u['created_at']),
            'paid_orders': orders, 'last_seen': iso(seen['last_seen']) if seen else None, 'chat_paused_until': iso(ban['banned_until']) if ban else None}


@bp.get('/api/admin/support/conversations')
@require_perm('chat.moderate')
def support_list():
    status = request.args.get('status', 'open')
    q = request.args.get('q', '').strip()[:60]
    with db() as con:
        rows = con.execute(
            """SELECT c.id, c.status, c.last_preview, c.last_message_at, u.id AS user_id, u.username, u.first_name, u.last_name, u.email, u.role, u.store_name,
                      (SELECT COUNT(*)::int FROM chat_messages m WHERE m.conversation_id=c.id AND m.id > c.staff_read_id AND NOT m.is_staff AND m.sender_id IS NOT NULL AND m.deleted_at IS NULL) AS unread
               FROM chat_conversations c JOIN users u ON u.id=c.buyer_id
               WHERE c.kind='support' AND c.last_message_id IS NOT NULL AND (%(status)s = 'all' OR c.status = %(status)s)
                 AND (%(q)s = '' OR u.username ILIKE %(like)s OR u.first_name ILIKE %(like)s OR u.email ILIKE %(like)s OR c.last_preview ILIKE %(like)s)
               ORDER BY (SELECT COUNT(*) FROM chat_messages m WHERE m.conversation_id=c.id AND m.id > c.staff_read_id AND NOT m.is_staff AND m.sender_id IS NOT NULL) > 0 DESC, c.last_message_at DESC LIMIT 100""",
            {'status': status if status in ('open', 'closed') else 'all', 'q': q, 'like': like_term(q)}).fetchall()
    return jsonify(conversations=[{'id': r['id'], 'status': r['status'], 'preview': r['last_preview'], 'last_message_at': iso(r['last_message_at']), 'unread': r['unread'],
                                   'sender': {'id': r['user_id'], 'username': r['username'], 'name': f"{r['first_name']} {r['last_name'] or ''}".strip(), 'email': r['email'], 'role': r['role'], 'store_name': r['store_name']}} for r in rows],
                   unread_total=sum(r['unread'] for r in rows))


@bp.get('/api/admin/support/conversations/<int:conversation_id>')
@require_perm('chat.moderate')
def support_detail(conversation_id):
    after = request.args.get('after', type=int)
    with db() as con:
        conv = con.execute("SELECT * FROM chat_conversations WHERE id=%s AND kind='support'", (conversation_id,)).fetchone()
        if not conv:
            return _err('Conversation not found.', 404)
        if after is None:
            messages = cs.fetch_messages(con, conversation_id, g.user['id'], limit=100, staff_view=True, show_flags=True)
            cs.audit(con, g.user, 'support_viewed', conversation_id=conversation_id, target_user_id=conv['buyer_id'])
        else:
            ids = [r['id'] for r in con.execute('SELECT id FROM chat_messages WHERE conversation_id=%s AND id > %s ORDER BY id LIMIT 100', (conversation_id, after)).fetchall()]
            messages = cs.fetch_messages(con, conversation_id, g.user['id'], ids=ids, staff_view=True, show_flags=True)
        con.execute('UPDATE chat_conversations SET staff_read_id=GREATEST(staff_read_id, COALESCE(last_message_id,0)) WHERE id=%s', (conversation_id,))
        return jsonify(conversation={'id': conv['id'], 'status': conv['status']}, sender=_sender_details(con, conv['buyer_id']), messages=messages)


@bp.post('/api/admin/support/conversations/<int:conversation_id>/reply')
@require_perm('chat.moderate')
def support_reply(conversation_id):
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', str(_body().get('body', ''))).strip()[:cs.MESSAGE_MAX]
    if not text:
        return _err('Write a reply first.')
    with db() as con:
        conv = con.execute("SELECT * FROM chat_conversations WHERE id=%s AND kind='support' FOR UPDATE", (conversation_id,)).fetchone()
        if not conv:
            return _err('Conversation not found.', 404)
        mid = cs.post_message(con, conversation_id, g.user['id'], 'text', text, is_staff=True)
        con.execute("UPDATE chat_conversations SET status='open', staff_read_id=%s WHERE id=%s", (mid, conversation_id))
        escrow_service.notify(con, conv['buyer_id'], 'STECH MART Support replied', text[:80], 'messages')
        cs.audit(con, g.user, 'support_reply', conversation_id=conversation_id, message_id=mid, target_user_id=conv['buyer_id'])
        return jsonify(message=cs.fetch_messages(con, conversation_id, g.user['id'], ids=[mid], staff_view=True)[0])


@bp.post('/api/admin/support/conversations/<int:conversation_id>/status')
@require_perm('chat.moderate')
def support_status(conversation_id):
    status = _body().get('status')
    if status not in ('open', 'closed'):
        return _err('Choose open or closed.')
    with db() as con:
        if not con.execute("UPDATE chat_conversations SET status=%s WHERE id=%s AND kind='support' RETURNING id", (status, conversation_id)).fetchone():
            return _err('Conversation not found.', 404)
        cs.audit(con, g.user, 'support_' + status, conversation_id=conversation_id)
    return jsonify(message='Conversation ' + status + '.')


# ============================================================================= reports + flagged messages
@bp.get('/api/admin/chat/reports')
@require_perm('chat.moderate')
def reports_list():
    status = request.args.get('status', 'open')
    with db() as con:
        rows = con.execute(
            """SELECT r.id, r.reason, r.details, r.status, r.created_at, r.conversation_id, r.message_id,
                      ru.id AS reporter_id, ru.username AS reporter, td.id AS reported_id, td.username AS reported, td.first_name AS reported_name,
                      COALESCE(m.body_original, m.body) AS snippet,
                      (SELECT COUNT(*)::int FROM chat_reports x WHERE x.reported_id=r.reported_id AND x.created_at > NOW() - INTERVAL '30 days') AS reports_against
               FROM chat_reports r JOIN users ru ON ru.id=r.reporter_id LEFT JOIN users td ON td.id=r.reported_id LEFT JOIN chat_messages m ON m.id=r.message_id
               WHERE (%s='all' OR r.status=%s) ORDER BY r.id DESC LIMIT 100""", (status, status)).fetchall()
    return jsonify(reports=[{'id': r['id'], 'reason': r['reason'], 'details': r['details'], 'status': r['status'], 'created_at': iso(r['created_at']), 'conversation_id': r['conversation_id'],
                             'message_id': r['message_id'], 'snippet': (r['snippet'] or '')[:160], 'reporter': {'id': r['reporter_id'], 'username': r['reporter']},
                             'reported': {'id': r['reported_id'], 'username': r['reported'], 'name': r['reported_name']}, 'reports_against': r['reports_against']} for r in rows])


@bp.get('/api/admin/chat/reports/<int:report_id>')
@require_perm('chat.moderate')
def report_detail(report_id):
    """The reported message with the messages around it. Reading this is logged."""
    with db() as con:
        r = con.execute('SELECT * FROM chat_reports WHERE id=%s', (report_id,)).fetchone()
        if not r:
            return _err('Report not found.', 404)
        around = r['message_id'] or (con.execute('SELECT last_message_id FROM chat_conversations WHERE id=%s', (r['conversation_id'],)).fetchone() or {}).get('last_message_id') or 0
        rows = con.execute(cs._MESSAGE_SQL + ' WHERE m.conversation_id=%s AND m.id BETWEEN %s AND %s ORDER BY m.id', (r['conversation_id'], around - 40, around + 15)).fetchall()
        messages = []
        for row in rows:
            msg = cs.public_message(row, g.user['id'], staff_view=False, show_flags=True)
            msg['sender'] = con.execute('SELECT username FROM users WHERE id=%s', (row['sender_id'],)).fetchone()['username'] if row['sender_id'] else 'system'
            if row['deleted_at']:                                   # the admin may judge a report even if the text was deleted afterwards
                msg['deleted_text'] = con.execute('SELECT COALESCE(body_original, body) AS t FROM chat_messages WHERE id=%s', (row['id'],)).fetchone()['t']
            msg['highlight'] = row['id'] == r['message_id']
            messages.append(msg)
        cs.audit(con, g.user, 'conversation_viewed_for_report', conversation_id=r['conversation_id'], message_id=r['message_id'], target_user_id=r['reported_id'], detail={'report_id': report_id})
        return jsonify(report={k: (iso(v) if k.endswith('_at') else v) for k, v in dict(r).items()}, messages=messages,
                       reported=_sender_details(con, r['reported_id']) if r['reported_id'] else None, reporter=_sender_details(con, r['reporter_id']))


@bp.post('/api/admin/chat/reports/<int:report_id>/resolve')
@require_perm('chat.moderate')
def report_resolve(report_id):
    data = _body()
    action = str(data.get('action', ''))
    if action not in ('dismiss', 'warn', 'delete_message', 'restrict'):
        return _err('Choose what to do about this report.')
    note = str(data.get('note', '')).strip()[:500]
    try:
        days = max(1, min(int(data.get('days') or 7), 365))
    except (TypeError, ValueError):
        return _err('Enter the number of days.')
    with db() as con:
        r = con.execute('SELECT * FROM chat_reports WHERE id=%s FOR UPDATE', (report_id,)).fetchone()
        if not r or r['status'] != 'open':
            return _err('Report not found or already handled.', 404)
        if action == 'delete_message':
            if not r['message_id']:
                return _err('This report is not about one message.')
            con.execute('UPDATE chat_messages SET deleted_at=NOW(), body_original=COALESCE(body_original, body) WHERE id=%s AND deleted_at IS NULL', (r['message_id'],))
            cs.add_event(con, r['conversation_id'], 'message', {'message_id': r['message_id']})
            cs.audit(con, g.user, 'message_deleted_by_admin', conversation_id=r['conversation_id'], message_id=r['message_id'], target_user_id=r['reported_id'], detail={'report_id': report_id})
        if action in ('warn', 'delete_message') and r['reported_id']:
            escrow_service.notify(con, r['reported_id'], 'Chat warning', note or 'A message of yours broke the chat rules. Further reports can pause your chat access.', 'messages')
        if action == 'restrict' and r['reported_id']:
            con.execute("INSERT INTO chat_restrictions(user_id,banned_until,reason,set_by) VALUES(%s,NOW() + %s * INTERVAL '1 day',%s,%s) ON CONFLICT (user_id) DO UPDATE SET banned_until=EXCLUDED.banned_until, reason=EXCLUDED.reason, set_by=EXCLUDED.set_by",
                        (r['reported_id'], days, note or 'Reported for breaking the chat rules', g.user['id']))
            escrow_service.notify(con, r['reported_id'], 'Chat access paused', f'Your chat access is paused for {days} day(s). {note}'.strip(), 'messages')
            cs.audit(con, g.user, 'user_chat_restricted', target_user_id=r['reported_id'], detail={'days': days, 'report_id': report_id})
        con.execute("UPDATE chat_reports SET status=%s, resolution=%s, resolution_note=%s, resolved_by=%s, resolved_at=NOW() WHERE id=%s",
                    ('dismissed' if action == 'dismiss' else 'resolved', action, note, g.user['id'], report_id))
        cs.audit(con, g.user, 'report_resolved', conversation_id=r['conversation_id'], target_user_id=r['reported_id'], detail={'report_id': report_id, 'action': action})
    return jsonify(message='Report handled.')


@bp.get('/api/admin/chat/flagged')
@require_perm('chat.moderate')
def flagged_list():
    """Messages the spam checker let through but marked suspicious. Only the flagged text is shown, not the whole chat."""
    with db() as con:
        rows = con.execute(
            """SELECT m.id, m.conversation_id, m.spam_score, COALESCE(m.body_original, m.body) AS body, m.created_at, u.id AS user_id, u.username
               FROM chat_messages m JOIN users u ON u.id=m.sender_id WHERE m.flagged AND m.deleted_at IS NULL ORDER BY m.id DESC LIMIT 50""").fetchall()
        cs.audit(con, g.user, 'flagged_viewed')
    return jsonify(messages=[{'id': r['id'], 'conversation_id': r['conversation_id'], 'score': r['spam_score'], 'body': r['body'][:300], 'created_at': iso(r['created_at']),
                              'sender': {'id': r['user_id'], 'username': r['username']}} for r in rows])


@bp.delete('/api/admin/chat/messages/<int:message_id>')
@require_perm('chat.moderate')
def admin_delete_message(message_id):
    with db() as con:
        row = con.execute('UPDATE chat_messages SET deleted_at=NOW(), body_original=COALESCE(body_original, body) WHERE id=%s AND deleted_at IS NULL RETURNING conversation_id, sender_id', (message_id,)).fetchone()
        if not row:
            return _err('Message not found.', 404)
        con.execute('UPDATE chat_messages SET flagged=FALSE WHERE id=%s', (message_id,))
        cs.add_event(con, row['conversation_id'], 'message', {'message_id': message_id})
        cs.audit(con, g.user, 'message_deleted_by_admin', conversation_id=row['conversation_id'], message_id=message_id, target_user_id=row['sender_id'])
    return jsonify(message='Message deleted.')


@bp.post('/api/admin/chat/users/<int:user_id>/restrict')
@require_perm('chat.moderate')
def restrict_user(user_id):
    data = _body()
    try:
        days = max(1, min(int(data.get('days') or 7), 365))
    except (TypeError, ValueError):
        return _err('Enter the number of days.')
    reason = str(data.get('reason', '')).strip()[:200]
    with db() as con:
        if con.execute('SELECT is_verified FROM users WHERE id=%s', (user_id,)).fetchone() is None:
            return _err('Person not found.', 404)
        con.execute("INSERT INTO chat_restrictions(user_id,banned_until,reason,set_by) VALUES(%s,NOW() + %s * INTERVAL '1 day',%s,%s) ON CONFLICT (user_id) DO UPDATE SET banned_until=EXCLUDED.banned_until, reason=EXCLUDED.reason, set_by=EXCLUDED.set_by",
                    (user_id, days, reason, g.user['id']))
        cs.audit(con, g.user, 'user_chat_restricted', target_user_id=user_id, detail={'days': days, 'reason': reason})
    return jsonify(message=f'Chat paused for {days} day(s).')


@bp.delete('/api/admin/chat/users/<int:user_id>/restrict')
@require_perm('chat.moderate')
def lift_restriction(user_id):
    with db() as con:
        con.execute('DELETE FROM chat_restrictions WHERE user_id=%s', (user_id,))
        cs.audit(con, g.user, 'user_chat_restored', target_user_id=user_id)
    return jsonify(message='Chat access restored.')


# ============================================================================= audit log + analytics
@bp.get('/api/admin/chat/audit')
@require_perm('chat.moderate')
def audit_list():
    limit, action = int_arg('limit', 100, 1, 300), request.args.get('action', '').strip()[:40]
    with db() as con:
        rows = con.execute(
            """SELECT a.id, a.action, a.actor_role, a.conversation_id, a.message_id, a.detail, a.created_at, au.username AS actor, tu.username AS target
               FROM chat_audit_log a LEFT JOIN users au ON au.id=a.actor_id LEFT JOIN users tu ON tu.id=a.target_user_id
               WHERE (%s='' OR a.action=%s) ORDER BY a.id DESC LIMIT %s""", (action, action, limit)).fetchall()
    return jsonify(entries=[{'id': r['id'], 'action': r['action'], 'actor': r['actor'] or 'system', 'actor_role': r['actor_role'], 'target': r['target'], 'conversation_id': r['conversation_id'],
                             'message_id': r['message_id'], 'detail': r['detail'], 'created_at': iso(r['created_at'])} for r in rows])


@bp.get('/api/admin/chat/analytics')
@require_perm('chat.moderate')
def analytics():
    days = int_arg('days', 30, 1, 365)
    with db() as con:
        one = lambda sql, *p: con.execute(sql, p).fetchone()['n']
        since = f"NOW() - {days} * INTERVAL '1 day'"
        daily = con.execute(
            f"""SELECT d::date AS day, COUNT(m.id)::int AS n FROM generate_series(CURRENT_DATE - {days - 1}, CURRENT_DATE, INTERVAL '1 day') d
                LEFT JOIN chat_messages m ON m.created_at::date = d::date AND m.kind <> 'system' GROUP BY d ORDER BY d""").fetchall()
        offers = con.execute(f"SELECT COUNT(*)::int AS made, COUNT(*) FILTER (WHERE status IN ('accepted','used'))::int AS accepted, COUNT(*) FILTER (WHERE status='used')::int AS bought FROM chat_offers WHERE created_at > {since}").fetchone()
        first_reply = con.execute(
            f"""SELECT ROUND(AVG(EXTRACT(EPOCH FROM (m2.created_at - m1.created_at)) / 60)::numeric, 1) AS minutes
                FROM (SELECT DISTINCT ON (conversation_id) conversation_id, sender_id, created_at FROM chat_messages WHERE sender_id IS NOT NULL AND NOT is_staff AND kind IN ('text','image','voice','offer') ORDER BY conversation_id, id) m1
                JOIN chat_conversations c ON c.id=m1.conversation_id AND c.kind='direct'
                JOIN LATERAL (SELECT created_at FROM chat_messages x WHERE x.conversation_id=m1.conversation_id AND x.sender_id IS NOT NULL AND x.sender_id <> m1.sender_id AND NOT x.is_staff ORDER BY x.id LIMIT 1) m2 ON TRUE
                WHERE m1.created_at > {since}""").fetchone()['minutes']
        top = con.execute(f"SELECT p.id, p.name, COUNT(*)::int AS chats FROM chat_conversations c JOIN products p ON p.id=c.product_id WHERE c.created_at > {since} GROUP BY p.id, p.name ORDER BY chats DESC LIMIT 5").fetchall()
        return jsonify(
            days=days,
            conversations={'total': one("SELECT COUNT(*)::int AS n FROM chat_conversations WHERE kind='direct'"), 'new': one(f"SELECT COUNT(*)::int AS n FROM chat_conversations WHERE kind='direct' AND created_at > {since}"),
                           'unanswered_24h': one("SELECT COUNT(*)::int AS n FROM chat_conversations c JOIN chat_messages m ON m.id=c.last_message_id WHERE c.kind='direct' AND m.sender_id IS NOT NULL AND m.sender_id=c.buyer_id AND m.created_at < NOW() - INTERVAL '24 hours' AND m.created_at > NOW() - INTERVAL '7 days'")},
            messages={'total': one(f"SELECT COUNT(*)::int AS n FROM chat_messages WHERE kind <> 'system' AND created_at > {since}"), 'images': one(f"SELECT COUNT(*)::int AS n FROM chat_messages WHERE kind='image' AND created_at > {since}"),
                      'voice': one(f"SELECT COUNT(*)::int AS n FROM chat_messages WHERE kind='voice' AND created_at > {since}"), 'per_day': [{'date': r['day'].isoformat(), 'count': r['n']} for r in daily]},
            active_users=one(f"SELECT COUNT(DISTINCT sender_id)::int AS n FROM chat_messages WHERE sender_id IS NOT NULL AND NOT is_staff AND created_at > {since}"),
            offers={'made': offers['made'], 'accepted': offers['accepted'], 'bought': offers['bought'], 'accept_rate': round(100 * offers['accepted'] / offers['made'], 1) if offers['made'] else 0},
            avg_first_reply_minutes=float(first_reply) if first_reply is not None else None,
            calls=one(f"SELECT COUNT(*)::int AS n FROM chat_audit_log WHERE action='call_started' AND created_at > {since}"),
            safety={'reports_open': one("SELECT COUNT(*)::int AS n FROM chat_reports WHERE status='open'"), 'reports_new': one(f'SELECT COUNT(*)::int AS n FROM chat_reports WHERE created_at > {since}'),
                    'spam_blocked': one(f"SELECT COUNT(*)::int AS n FROM chat_audit_log WHERE action='spam_blocked' AND created_at > {since}"),
                    'flagged_open': one('SELECT COUNT(*)::int AS n FROM chat_messages WHERE flagged AND deleted_at IS NULL'), 'blocks': one(f"SELECT COUNT(*)::int AS n FROM chat_audit_log WHERE action='user_blocked' AND created_at > {since}"),
                    'restricted_now': one('SELECT COUNT(*)::int AS n FROM chat_restrictions WHERE banned_until > NOW()')},
            support={'open': one("SELECT COUNT(*)::int AS n FROM chat_conversations WHERE kind='support' AND status='open' AND last_message_id IS NOT NULL"), 'new': one(f"SELECT COUNT(*)::int AS n FROM chat_conversations WHERE kind='support' AND created_at > {since}")},
            top_products=[{'id': r['id'], 'name': r['name'], 'chats': r['chats']} for r in top])
