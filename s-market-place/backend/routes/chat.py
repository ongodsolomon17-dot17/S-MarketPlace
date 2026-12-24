"""Built-in chat for members: conversations, messages, files, offers, calls, safety and AI helpers.

How "real time" works: the browser asks GET /api/chat/sync every couple of seconds (and about every 12 s when the chat is
closed). Everything that happens is written to chat_events, so it works across several server processes with no extra service.
"""
import re
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from flask import Blueprint, current_app, g, jsonify, request

import ai_service
import chat_service as cs
import config
import escrow_service
from auth import require_login
from database import db
from helpers import TOO_MANY_MESSAGE, int_arg, iso, like_term, too_many_requests
from routes.social import record_share

bp = Blueprint('chat', __name__)
_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _clean(text, limit=cs.MESSAGE_MAX):
    return _CONTROL.sub('', str(text or '')).strip()[:limit]


def _err(message, status=400, **extra):
    return jsonify(error=message, **extra), status


def _naira(value):
    value = Decimal(value)
    return '₦' + (f'{value:,.0f}' if value == value.to_integral_value() else f'{value:,.2f}')


# ----------------------------------------------------------------------------- loading + guards
def _load(con, conversation_id, user_id):
    """(conversation, member) when this person belongs to the conversation, else (None, None)."""
    conv = con.execute('SELECT * FROM chat_conversations WHERE id=%s', (conversation_id,)).fetchone()
    member = con.execute('SELECT * FROM chat_members WHERE conversation_id=%s AND user_id=%s', (conversation_id, user_id)).fetchone() if conv else None
    return (conv, member) if member else (None, None)


def _other_id(conv, me):
    return conv['trader_id'] if conv['buyer_id'] == me else conv['buyer_id']


def _sending_guard(con, user, conv):
    """None if this person may send in this conversation right now, else an error response."""
    ban = cs.active_restriction(con, user['id'])
    if ban:
        return _err(f"Your chat access is paused until {ban['banned_until'].strftime('%d %b %Y')}.", 403)
    if conv['kind'] == 'direct':
        other = _other_id(conv, user['id'])
        if cs.is_blocked(con, user['id'], other):
            return _err("You can't message this person.", 403)
        if con.execute('SELECT 1 FROM users WHERE id=%s', (other,)).fetchone() is None:
            return _err('This account no longer exists.', 410)
    if cs.message_rate_exceeded(con, user['id']):
        return _err('You are sending messages too fast. Please slow down for a minute.', 429)
    return None


def _product_card(con, product_id):
    if not product_id:
        return None
    row = con.execute('SELECT p.id, p.name, p.price, p.image, p.stock, p.is_active, u.store_name, u.username FROM products p JOIN users u ON u.id=p.trader_id WHERE p.id=%s', (product_id,)).fetchone()
    if not row:
        return None
    return {'id': row['id'], 'name': row['name'], 'price': float(row['price']), 'image': row['image'], 'available': bool(row['is_active'] and row['stock'] > 0),
            'store_name': row['store_name'], 'trader_username': row['username']}


def _order_card(con, item_id):
    """Payment status, delivery status and a MASKED transaction reference for the order this chat is about."""
    if not item_id:
        return None
    r = con.execute(
        """SELECT oi.id, oi.order_id, oi.product_name, oi.quantity, oi.unit_price, oi.fulfilment_status, oi.escrow_status,
                  o.status AS order_status, o.paid_at, o.payment_reference
           FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE oi.id=%s""", (item_id,)).fetchone()
    if not r:
        return None
    ref = r['payment_reference'] or ''
    escrow = {'held': 'Held safely in escrow', 'released': 'Released to the trader', 'refunded': 'Refunded', 'disputed': 'Under review'}.get(r['escrow_status'], r['escrow_status'])
    return {'item_id': r['id'], 'order_id': r['order_id'], 'product_name': r['product_name'], 'quantity': r['quantity'],
            'total': float(r['unit_price'] * r['quantity']), 'payment_status': 'Paid' if r['order_status'] == 'Paid' else r['order_status'],
            'escrow': escrow, 'delivery': r['fulfilment_status'], 'paid_at': iso(r['paid_at']),
            'reference': (ref[:4] + '••••' + ref[-4:]) if len(ref) > 10 else ('••••' if ref else '')}


def _summary(con, conv, user, unread=0, member=None):
    me = user['id']
    out = {'id': conv['id'], 'kind': conv['kind'], 'subject': conv['subject'], 'status': conv['status'], 'unread': unread,
           'last_preview': conv['last_preview'], 'last_message_at': iso(conv['last_message_at']), 'product': None, 'order': None,
           'blocked': False, 'can_offer': False, 'my_role': 'trader' if conv['trader_id'] == me else 'buyer'}
    if conv['kind'] == 'support':
        out['other'] = {'id': None, 'name': 'STECH MART Support', 'role': 'support', 'is_verified': True, 'online': None, 'last_seen': None, 'profile_image': ''}
        return out
    other = cs.party(con, me, _other_id(conv, me))
    out['other'] = other
    out['product'] = _product_card(con, conv['product_id'])
    out['order'] = _order_card(con, conv['order_item_id'])
    out['blocked'] = con.execute('SELECT 1 FROM chat_blocks WHERE blocker_id=%s AND blocked_id=%s', (me, _other_id(conv, me))).fetchone() is not None
    out['can_offer'] = bool(out['product'] and out['product']['available'] and not conv['order_item_id'])
    return out


# ----------------------------------------------------------------------------- config / settings
@bp.get('/api/chat/config')
@require_login
def chat_config():
    return jsonify(ice_servers=config.CHAT_ICE_SERVERS, ai=ai_service.enabled(), languages=cs.LANGUAGES,
                   limits={'image_mb': 5, 'voice_seconds': cs.VOICE_MAX_SECONDS, 'message_chars': cs.MESSAGE_MAX, 'edit_minutes': cs.EDIT_MINUTES})


@bp.get('/api/chat/settings')
@require_login
def get_chat_settings():
    with db() as con:
        return jsonify(settings=cs.get_settings(con, g.user['id']))


@bp.put('/api/chat/settings')
@bp.post('/api/chat/settings')
@require_login
def save_chat_settings():
    data = _body()
    current = None
    with db() as con:
        current = cs.get_settings(con, g.user['id'])
        for key in ('show_online', 'read_receipts', 'allow_new_chats', 'smart_replies'):
            if key in data:
                if not isinstance(data[key], bool):
                    return _err('Invalid setting.')
                current[key] = data[key]
        if 'translate_to' in data:
            lang = str(data['translate_to'] or '')
            if lang and lang not in cs.LANGUAGES:
                return _err('That language is not available.')
            current['translate_to'] = lang
        con.execute(
            """INSERT INTO chat_settings(user_id,show_online,read_receipts,allow_new_chats,smart_replies,translate_to) VALUES(%s,%s,%s,%s,%s,%s)
               ON CONFLICT (user_id) DO UPDATE SET show_online=EXCLUDED.show_online, read_receipts=EXCLUDED.read_receipts,
               allow_new_chats=EXCLUDED.allow_new_chats, smart_replies=EXCLUDED.smart_replies, translate_to=EXCLUDED.translate_to""",
            (g.user['id'], current['show_online'], current['read_receipts'], current['allow_new_chats'], current['smart_replies'], current['translate_to']))
    return jsonify(message='Chat settings saved.', settings=current)


# ----------------------------------------------------------------------------- starting conversations
@bp.post('/api/chat/start')
@require_login
def start_conversation():
    """Open (or find) the chat with a trader: about their shop, a product, or an order."""
    data, user = _body(), g.user
    try:
        product_id = int(data['product_id']) if data.get('product_id') not in (None, '') else None
        order_item_id = int(data['order_item_id']) if data.get('order_item_id') not in (None, '') else None
    except (TypeError, ValueError):
        return _err('That is not a valid link.')
    username = str(data.get('trader') or '').strip()
    with db() as con:
        ban = cs.active_restriction(con, user['id'])
        if ban:
            return _err(f"Your chat access is paused until {ban['banned_until'].strftime('%d %b %Y')}.", 403)
        if order_item_id:
            item = con.execute("SELECT oi.trader_id, oi.product_id, o.buyer_id FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE oi.id=%s AND o.status='Paid'", (order_item_id,)).fetchone()
            if not item or user['id'] not in (item['trader_id'], item['buyer_id']):
                return _err('Order not found.', 404)
            buyer_id, trader_id, product_id = item['buyer_id'], item['trader_id'], item['product_id']
        else:
            if product_id:
                product = con.execute('SELECT trader_id FROM products WHERE id=%s AND is_active', (product_id,)).fetchone()
                if not product:
                    return _err('That product is not available.', 404)
                trader_id = product['trader_id']
            else:
                trader = con.execute("SELECT id FROM users WHERE username=%s AND role='trader'", (username,)).fetchone()
                if not trader:
                    return _err('Shop not found.', 404)
                trader_id = trader['id']
            if trader_id == user['id']:
                return _err('That is your own shop.')
            buyer_id = user['id']
        other = trader_id if user['id'] == buyer_id else buyer_id
        if cs.is_blocked(con, user['id'], other):
            return _err("You can't message this person.", 403)
        # One chat per pair of people: whatever it is about, it continues in the same place.
        where = "kind='direct' AND LEAST(buyer_id,trader_id)=LEAST(%s::bigint,%s::bigint) AND GREATEST(buyer_id,trader_id)=GREATEST(%s::bigint,%s::bigint)"
        params = (buyer_id, trader_id, buyer_id, trader_id)
        conv = con.execute(f'SELECT * FROM chat_conversations WHERE {where} FOR UPDATE', params).fetchone()
        created = False
        if not conv:
            if user['id'] == buyer_id and not cs.get_settings(con, trader_id)['allow_new_chats']:
                return _err('This trader is not accepting new chats right now.', 403)
            if cs.conversation_rate_exceeded(con, user['id']):
                return _err(TOO_MANY_MESSAGE, 429)
            conv = con.execute("INSERT INTO chat_conversations(kind,buyer_id,trader_id) VALUES('direct',%s,%s) ON CONFLICT DO NOTHING RETURNING *",
                               (buyer_id, trader_id)).fetchone()
            created = bool(conv)
            if not conv:                                                   # someone created it a moment ago
                conv = con.execute(f'SELECT * FROM chat_conversations WHERE {where}', params).fetchone()
            for member in (buyer_id, trader_id):
                con.execute('INSERT INTO chat_members(conversation_id,user_id) VALUES(%s,%s) ON CONFLICT DO NOTHING', (conv['id'], member))
            if created:
                cs.audit(con, user, 'conversation_created', conversation_id=conv['id'], target_user_id=other, detail={'product_id': product_id, 'order_item_id': order_item_id})
        # What the chat is about right now (the pinned card) follows what was just opened.
        new_order = bool(order_item_id) and conv['order_item_id'] != order_item_id
        if order_item_id or product_id:
            conv = con.execute('UPDATE chat_conversations SET buyer_id=%s, trader_id=%s, product_id=%s, order_item_id=%s WHERE id=%s RETURNING *',
                               (buyer_id, trader_id, product_id, order_item_id, conv['id'])).fetchone()
        if new_order:
            card = _order_card(con, order_item_id)
            cs.post_message(con, conv['id'], None, 'system', f"This chat is about order #{card['order_id']}: {card['product_name']} × {card['quantity']}. Payment: {card['payment_status']}. Delivery: {card['delivery']}.", meta={'order_item_id': order_item_id})
            conv = con.execute('SELECT * FROM chat_conversations WHERE id=%s', (conv['id'],)).fetchone()
        return jsonify(conversation=_summary(con, conv, user))


@bp.post('/api/chat/support')
@require_login
def open_support():
    """The member's chat with the STECH MART team (shown in the About tab). One per member."""
    user = g.user
    with db() as con:
        conv = con.execute("SELECT * FROM chat_conversations WHERE kind='support' AND buyer_id=%s", (user['id'],)).fetchone()
        if not conv:
            conv = con.execute("INSERT INTO chat_conversations(kind,buyer_id,subject) VALUES('support',%s,'Support') ON CONFLICT DO NOTHING RETURNING *", (user['id'],)).fetchone() \
                or con.execute("SELECT * FROM chat_conversations WHERE kind='support' AND buyer_id=%s", (user['id'],)).fetchone()
            con.execute('INSERT INTO chat_members(conversation_id,user_id) VALUES(%s,%s) ON CONFLICT DO NOTHING', (conv['id'], user['id']))
            cs.post_message(con, conv['id'], None, 'system', 'Hi! Tell us how we can help. A member of the STECH MART team will reply here.', is_staff=True)
            conv = con.execute('SELECT * FROM chat_conversations WHERE id=%s', (conv['id'],)).fetchone()
        member = con.execute('SELECT * FROM chat_members WHERE conversation_id=%s AND user_id=%s', (conv['id'], user['id'])).fetchone()
        return jsonify(conversation=_summary(con, conv, user, cs.unread_by_conversation(con, user['id']).get(conv['id'], 0), member))


# ----------------------------------------------------------------------------- listing, reading
@bp.get('/api/chat/conversations')
@require_login
def list_conversations():
    """The signed-in person's chats, newest first. ?filter=unread | reply (waiting for my answer),
    ?before=<last_message_id of the last row> for the next page, ?limit=N (default 40)."""
    user = g.user
    mode = request.args.get('filter', 'all')
    limit = int_arg('limit', 40, 1, 100)
    before = int_arg('before', 0, 0, 2**62)
    with db() as con:
        cs.touch_presence(con, user['id'])
        unread = cs.unread_by_conversation(con, user['id'])
        sql = """SELECT c.*, lm.sender_id AS last_sender_id, lm.kind AS last_kind, lm.is_staff AS last_is_staff
                 FROM chat_conversations c JOIN chat_members cm ON cm.conversation_id=c.id AND cm.user_id=%s
                 LEFT JOIN chat_messages lm ON lm.id = c.last_message_id
                 WHERE c.last_message_id IS NOT NULL AND c.last_message_id > cm.hidden_before_id"""
        args = [user['id']]
        if before:
            sql += ' AND c.last_message_id < %s'; args.append(before)
        if mode == 'unread':
            ids = [k for k, v in unread.items() if v]
            sql += ' AND c.id = ANY(%s)'; args.append(ids)
        elif mode == 'reply':       # the other person spoke last and I have not answered yet
            sql += " AND c.kind <> 'support' AND lm.kind IN ('text','image','voice','offer') AND lm.sender_id IS NOT NULL AND lm.sender_id <> %s"
            args.append(user['id'])
        rows = con.execute(sql + ' ORDER BY c.last_message_id DESC LIMIT %s', args + [limit]).fetchall()
        items = [_summary(con, r, user, unread.get(r['id'], 0)) for r in rows]
        for item, row in zip(items, rows):
            item['needs_reply'] = bool(row['last_sender_id'] and row['last_sender_id'] != user['id'] and row['last_kind'] in ('text', 'image', 'voice', 'offer') and row['kind'] != 'support')
            item['last_message_id'] = row['last_message_id']
    return jsonify(conversations=items, unread_total=sum(unread.values()), has_more=len(rows) == limit)


@bp.get('/api/chat/conversations/<int:conversation_id>')
@require_login
def read_conversation(conversation_id):
    user = g.user
    with db() as con:
        conv, member = _load(con, conversation_id, user['id'])
        if not conv:
            return _err('Conversation not found.', 404)
        cs.touch_presence(con, user['id'])
        before = request.args.get('before', type=int)
        limit = 40
        messages = cs.fetch_messages(con, conversation_id, user['id'], before=before, limit=limit + 1, floor=member['hidden_before_id'])
        has_more = len(messages) > limit
        messages = messages[-limit:]
        con.execute('UPDATE chat_members SET last_delivered_id=GREATEST(last_delivered_id,%s) WHERE conversation_id=%s AND user_id=%s', (conv['last_message_id'] or 0, conversation_id, user['id']))
        unread = cs.unread_by_conversation(con, user['id']).get(conversation_id, 0)
        return jsonify(conversation=_summary(con, conv, user, unread, member), messages=messages, has_more=has_more, receipts=_receipts(con, conv, user['id']),
                       my_last_read_id=member['last_read_id'])


def _receipts(con, conv, me):
    """How far the other person has received / read, honouring their 'read receipts' switch."""
    if conv['kind'] != 'direct':
        return None
    other = con.execute('SELECT last_delivered_id, last_read_id FROM chat_members WHERE conversation_id=%s AND user_id=%s', (conv['id'], _other_id(conv, me))).fetchone()
    if not other:
        return None
    shows = cs.get_settings(con, _other_id(conv, me))['read_receipts'] and cs.get_settings(con, me)['read_receipts']
    return {'delivered_id': other['last_delivered_id'], 'read_id': other['last_read_id'] if shows else None}


@bp.post('/api/chat/conversations/<int:conversation_id>/read')
@require_login
def mark_read(conversation_id):
    user = g.user
    with db() as con:
        conv, member = _load(con, conversation_id, user['id'])
        if not conv:
            return _err('Conversation not found.', 404)
        up_to = _body().get('up_to_id') or conv['last_message_id'] or 0
        try:
            up_to = min(int(up_to), conv['last_message_id'] or 0)
        except (TypeError, ValueError):
            return _err('Invalid message.')
        con.execute('UPDATE chat_members SET last_read_id=GREATEST(last_read_id,%s), last_delivered_id=GREATEST(last_delivered_id,%s) WHERE conversation_id=%s AND user_id=%s', (up_to, up_to, conversation_id, user['id']))
        if cs.get_settings(con, user['id'])['read_receipts'] and up_to > member['last_read_id']:
            cs.add_event(con, conversation_id, 'read', {'user_id': user['id'], 'last_read_id': up_to})
    return jsonify(ok=True)


@bp.post('/api/chat/conversations/<int:conversation_id>/typing')
@require_login
def typing(conversation_id):
    user = g.user
    with db() as con:
        conv, _member = _load(con, conversation_id, user['id'])
        if not conv:
            return _err('Conversation not found.', 404)
        con.execute("INSERT INTO chat_typing(conversation_id,user_id,until) VALUES(%s,%s,NOW() + %s * INTERVAL '1 second') ON CONFLICT (conversation_id,user_id) DO UPDATE SET until=EXCLUDED.until", (conversation_id, user['id'], cs.TYPING_SECONDS))
    return jsonify(ok=True)


@bp.delete('/api/chat/conversations/<int:conversation_id>')
@require_login
def hide_conversation(conversation_id):
    """'Delete chat' for ME: it disappears from my list (the other person keeps theirs)."""
    user = g.user
    with db() as con:
        conv, _member = _load(con, conversation_id, user['id'])
        if not conv:
            return _err('Conversation not found.', 404)
        con.execute('UPDATE chat_members SET hidden_before_id=%s, last_read_id=GREATEST(last_read_id,%s) WHERE conversation_id=%s AND user_id=%s', (conv['last_message_id'] or 0, conv['last_message_id'] or 0, conversation_id, user['id']))
    return jsonify(message='Chat deleted from your list.')


# ----------------------------------------------------------------------------- sending
@bp.post('/api/chat/conversations/<int:conversation_id>/messages')
@require_login
def send_message(conversation_id):
    """Send text (JSON) or a picture / voice message (multipart form with a `file`)."""
    user = g.user
    upload = request.files.get('file')
    data = request.form if upload else _body()
    kind = str(data.get('kind') or ('image' if upload else 'text'))
    if kind not in ('text', 'image', 'voice') or (kind != 'text') != bool(upload):
        return _err('Choose a picture or a recording to send.' if kind != 'text' else 'Write a message first.')
    text = _clean(data.get('body'))
    if kind == 'text' and not text:
        return _err('Write a message first.')
    file_bytes = upload.read(cs.IMAGE_MAX_BYTES + 1) if upload else b''
    try:
        reply_to = int(data['reply_to_id']) if data.get('reply_to_id') not in (None, '') else None
    except (TypeError, ValueError):
        return _err('Invalid reply.')
    with db() as con:
        conv, member = _load(con, conversation_id, user['id'])
        if not conv:
            return _err('Conversation not found.', 404)
        guard = _sending_guard(con, user, conv)
        if guard:
            return guard
        if reply_to and not con.execute('SELECT 1 FROM chat_messages WHERE id=%s AND conversation_id=%s', (reply_to, conversation_id)).fetchone():
            return _err('That message is no longer here.')
        score, reasons = (0, [])
        if text:
            score, reasons = cs.spam_check(con, user, text)
            if score >= cs.BLOCK_SCORE:
                cs.audit(con, user, 'spam_blocked', conversation_id=conversation_id, detail={'score': score, 'reasons': reasons})
                return _err('That message looks like spam or breaks the chat rules (for example sharing links or asking for payment outside the app).', 422, spam=True)
        file_url = file_type = ''
        file_size = duration = 0
        if upload:
            if cs.upload_rate_exceeded(con, user['id']):
                return _err(TOO_MANY_MESSAGE, 429)
            try:
                if kind == 'image':
                    file_bytes, file_type = cs.validate_image(file_bytes)
                else:
                    file_type, duration = cs.validate_voice(file_bytes, data.get('duration'))
                file_url = cs.upload_chat_file(file_bytes, file_type, kind)
                file_size = len(file_bytes)
            except cs.ChatFileError as error:
                return _err(str(error), 400)
            except Exception:    # noqa: BLE001  (storage trouble must not leak details)
                current_app.logger.exception('Chat upload failed')
                return _err('The file could not be sent. Please try again.', 502)
        first_ever = conv['last_message_id'] is None
        staff_unread_before = conv['kind'] == 'support' and (conv['last_message_id'] or 0) <= conv['staff_read_id']
        mid = cs.post_message(con, conversation_id, user['id'], kind, text, file_url=file_url, file_type=file_type, file_size=file_size, duration=duration,
                              reply_to_id=reply_to, spam_score=score, flagged=score >= cs.FLAG_SCORE)
        if score >= cs.FLAG_SCORE:
            cs.audit(con, user, 'message_flagged', conversation_id=conversation_id, message_id=mid, detail={'score': score, 'reasons': reasons})
        if conv['kind'] == 'support':
            con.execute("UPDATE chat_conversations SET status='open' WHERE id=%s", (conversation_id,))
            if staff_unread_before:
                escrow_service.notify_admins(con, 'New support message', f"{user['first_name']} wrote: {text[:80]}", 'admin')
        elif first_ever:
            name = user.get('store_name') if user['role'] == 'trader' and user.get('store_name') else user['first_name']
            escrow_service.notify(con, _other_id(conv, user['id']), f'New message from {name}', text[:80] or 'Sent you a file.', 'messages')
        message = cs.fetch_messages(con, conversation_id, user['id'], ids=[mid])[0]
        _maybe_auto_reply(con, conv, user)
    return jsonify(message=message)


def _maybe_auto_reply(con, conv, sender):
    """A buyer wrote to a trader who is away or on vacation: send the trader's own away message (at most once every 12 hours per chat)."""
    if conv['kind'] != 'direct' or sender['id'] == conv['trader_id']:
        return
    t = con.execute('SELECT id, away_on, away_message, vacation_on, vacation_until, vacation_message FROM users WHERE id=%s', (conv['trader_id'],)).fetchone()
    if not t:
        return
    from routes.trader_tools import vacation_active
    on_vacation = vacation_active(t)
    note = (t['vacation_message'] if on_vacation and t['vacation_message'] else '') or (t['away_message'] if t['away_on'] else '')
    if not (on_vacation or t['away_on']):
        return
    if not note:
        note = 'This shop is on vacation, so new orders are paused. I will reply when I am back.'
    recent = con.execute("""SELECT 1 FROM chat_messages WHERE conversation_id=%s AND sender_id=%s AND meta->>'auto' = 'true'
                           AND created_at > NOW() - INTERVAL '12 hours' LIMIT 1""", (conv['id'], conv['trader_id'])).fetchone()
    if recent:
        return
    cs.post_message(con, conv['id'], conv['trader_id'], 'text', ('🌙 Auto-reply: ' + note)[:cs.MESSAGE_MAX], meta={'auto': True})


@bp.post('/api/chat/conversations/<int:conversation_id>/share-product')
@require_login
def share_product(conversation_id):
    """Send a product into one of my chats; it is shown as a tappable product card."""
    user = g.user
    try:
        product_id = int(_body().get('product_id'))
    except (TypeError, ValueError):
        return _err('Choose a product to share.')
    with db() as con:
        conv, _member = _load(con, conversation_id, user['id'])
        if not conv:
            return _err('Conversation not found.', 404)
        guard = _sending_guard(con, user, conv)
        if guard:
            return guard
        card = _product_card(con, product_id)
        if not card or not con.execute('SELECT 1 FROM products WHERE id=%s AND is_active', (product_id,)).fetchone():
            return _err('That product is not available.', 404)
        body = f"Shared a product: {card['name']} · {_naira(card['price'])}"[:cs.MESSAGE_MAX]
        first_ever = conv['last_message_id'] is None
        shared = {key: card[key] for key in ('id', 'name', 'price', 'image', 'store_name')}
        mid = cs.post_message(con, conversation_id, user['id'], 'text', body, meta={'shared_product': shared})
        if conv['kind'] == 'direct':           # sharing one of that shop's products pins it, so an offer can be made on it
            con.execute('UPDATE chat_conversations c SET product_id=p.id, order_item_id=NULL FROM products p WHERE c.id=%s AND p.id=%s AND p.trader_id=c.trader_id', (conversation_id, product_id))
        record_share(con, user['id'], product_id, 'chat')
        if conv['kind'] == 'support':
            con.execute("UPDATE chat_conversations SET status='open' WHERE id=%s", (conversation_id,))
        elif first_ever:
            name = user.get('store_name') if user['role'] == 'trader' and user.get('store_name') else user['first_name']
            escrow_service.notify(con, _other_id(conv, user['id']), f'New message from {name}', body[:80], 'messages')
        message = cs.fetch_messages(con, conversation_id, user['id'], ids=[mid])[0]
    return jsonify(message=message)


@bp.patch('/api/chat/messages/<int:message_id>')
@require_login
def edit_message(message_id):
    user, text = g.user, _clean(_body().get('body'))
    if not text:
        return _err('A message cannot be empty. Delete it instead.')
    with db() as con:
        row = con.execute('SELECT id, conversation_id, sender_id, kind, body, deleted_at, is_staff, meta, (created_at < NOW() - %s * INTERVAL \'1 minute\') AS too_old FROM chat_messages WHERE id=%s',
                          (cs.EDIT_MINUTES, message_id)).fetchone()
        if not row or row['sender_id'] != user['id'] or row['is_staff']:
            return _err('Message not found.', 404)
        if row['kind'] != 'text' or row['deleted_at'] or (row['meta'] or {}).get('shared_product'):
            return _err('This message cannot be edited.')
        if row['too_old']:
            return _err(f'Messages can be edited for {cs.EDIT_MINUTES} minutes after they are sent.')
        conv, _member = _load(con, row['conversation_id'], user['id'])
        guard = _sending_guard(con, user, conv) if conv else _err('Conversation not found.', 404)
        if guard:
            return guard
        score, reasons = cs.spam_check(con, user, text)
        if score >= cs.BLOCK_SCORE:
            return _err('That message looks like spam or breaks the chat rules.', 422, spam=True)
        con.execute('UPDATE chat_messages SET body_original=COALESCE(body_original, body), body=%s, edited_at=NOW(), flagged=flagged OR %s WHERE id=%s', (text, score >= cs.FLAG_SCORE, message_id))
        con.execute("DELETE FROM chat_translations WHERE message_id=%s", (message_id,))
        cs.add_event(con, row['conversation_id'], 'message', {'message_id': message_id})
        return jsonify(message=cs.fetch_messages(con, row['conversation_id'], user['id'], ids=[message_id])[0])


@bp.delete('/api/chat/messages/<int:message_id>')
@require_login
def delete_message(message_id):
    """'Delete for everyone'. The text stays in the database only so a report can still be judged; nobody in the chat sees it."""
    user = g.user
    with db() as con:
        row = con.execute('SELECT id, conversation_id, sender_id, kind, body, offer_id, is_staff, deleted_at FROM chat_messages WHERE id=%s', (message_id,)).fetchone()
        if not row or row['sender_id'] != user['id'] or row['is_staff'] or row['kind'] == 'system':
            return _err('Message not found.', 404)
        if row['deleted_at']:
            return jsonify(ok=True)
        con.execute('UPDATE chat_messages SET deleted_at=NOW(), body_original=COALESCE(body_original, body) WHERE id=%s', (message_id,))
        if row['offer_id']:
            con.execute("UPDATE chat_offers SET status='withdrawn', responded_at=NOW() WHERE id=%s AND status='pending'", (row['offer_id'],))
        con.execute("UPDATE chat_conversations SET last_preview=%s WHERE id=%s AND last_message_id=%s", (cs.preview_text('text', '', True), row['conversation_id'], message_id))
        cs.add_event(con, row['conversation_id'], 'message', {'message_id': message_id})
        cs.audit(con, user, 'message_deleted', conversation_id=row['conversation_id'], message_id=message_id)
    return jsonify(ok=True)


# ----------------------------------------------------------------------------- search
@bp.get('/api/chat/search')
@require_login
def search():
    user, q = g.user, request.args.get('q', '').strip()[:60]
    if len(q) < 2:
        return jsonify(conversations=[], messages=[])
    term = like_term(q)
    with db() as con:
        convs = con.execute(
            """SELECT DISTINCT c.* FROM chat_conversations c JOIN chat_members cm ON cm.conversation_id=c.id AND cm.user_id=%(me)s
               LEFT JOIN users u ON u.id = (CASE WHEN c.buyer_id=%(me)s THEN c.trader_id ELSE c.buyer_id END) LEFT JOIN products p ON p.id=c.product_id
               WHERE c.last_message_id > cm.hidden_before_id AND (u.store_name ILIKE %(t)s OR u.first_name ILIKE %(t)s OR u.username ILIKE %(t)s OR p.name ILIKE %(t)s)
               LIMIT 20""", {'me': user['id'], 't': term}).fetchall()
        hits = con.execute(
            """SELECT m.id, m.conversation_id, m.body, m.kind, m.created_at FROM chat_messages m JOIN chat_members cm ON cm.conversation_id=m.conversation_id AND cm.user_id=%s
               WHERE m.deleted_at IS NULL AND m.kind IN ('text','image') AND m.id > cm.hidden_before_id AND NOT (cm.user_id = ANY(m.hidden_for)) AND m.body ILIKE %s ORDER BY m.id DESC LIMIT 30""", (user['id'], term)).fetchall()
        names = {}
        for h in hits:
            if h['conversation_id'] not in names:
                c = con.execute('SELECT * FROM chat_conversations WHERE id=%s', (h['conversation_id'],)).fetchone()
                names[h['conversation_id']] = _summary(con, c, user)['other']['name']
        return jsonify(conversations=[_summary(con, c, user) for c in convs],
                       messages=[{'id': h['id'], 'conversation_id': h['conversation_id'], 'body': h['body'][:140], 'created_at': iso(h['created_at']), 'other_name': names[h['conversation_id']]} for h in hits])


# ----------------------------------------------------------------------------- real-time sync
@bp.get('/api/chat/sync')
@require_login
def sync():
    """Everything new since `since`: messages (new / edited / deleted), read marks, call signals, typing and online state."""
    if too_many_requests('chat-sync', 150, 60):
        return _err(TOO_MANY_MESSAGE, 429)
    user, since = g.user, request.args.get('since', type=int)
    active = request.args.get('active', type=int)
    with db() as con:
        cs.touch_presence(con, user['id'])
        mine = [r['conversation_id'] for r in con.execute('SELECT conversation_id FROM chat_members WHERE user_id=%s', (user['id'],)).fetchall()]
        last = con.execute('SELECT COALESCE(MAX(id),0) AS n FROM chat_events').fetchone()['n']
        events, messages = [], []
        if since is not None and mine:
            rows = con.execute(
                """SELECT id, conversation_id, type, payload FROM chat_events WHERE id > %s AND id <= %s AND conversation_id = ANY(%s)
                   AND (to_user_id IS NULL OR to_user_id=%s) ORDER BY id LIMIT 300""", (since, last, mine, user['id'])).fetchall()
            ids = []
            for r in rows:
                if r['type'] == 'message':
                    ids.append(r['payload']['message_id'])
                elif r['payload'].get('user_id') != user['id'] and r['payload'].get('from') != user['id']:
                    events.append({'id': r['id'], 'conversation_id': r['conversation_id'], 'type': r['type'], 'payload': r['payload']})
            if ids:
                messages = [m for m in cs.fetch_messages_any(con, list(dict.fromkeys(ids)), user['id']) if m['conversation_id'] in mine]
        typing_ids, receipts, presence = [], None, None
        if active and active in mine:
            typing_ids = [r['user_id'] for r in con.execute('SELECT user_id FROM chat_typing WHERE conversation_id=%s AND user_id<>%s AND until > NOW()', (active, user['id'])).fetchall()]
            conv = con.execute('SELECT * FROM chat_conversations WHERE id=%s', (active,)).fetchone()
            receipts = _receipts(con, conv, user['id'])
            presence = cs.party(con, user['id'], _other_id(conv, user['id'])) if conv['kind'] == 'direct' else None
        con.execute('UPDATE chat_members cm SET last_delivered_id=c.last_message_id FROM chat_conversations c WHERE cm.conversation_id=c.id AND cm.user_id=%s AND c.last_message_id > cm.last_delivered_id', (user['id'],))
        unread = cs.unread_by_conversation(con, user['id'])
    return jsonify(last_event_id=last, messages=messages, events=events, typing=typing_ids, receipts=receipts, presence=presence,
                   unread_total=sum(unread.values()), unread=unread)


# ----------------------------------------------------------------------------- offers
def _lapse_old_offers(con, conversation_id):
    con.execute("UPDATE chat_offers SET status='withdrawn' WHERE conversation_id=%s AND status='pending' AND expires_at < NOW()", (conversation_id,))


def _offer_numbers(data, product):
    try:
        amount = Decimal(str(data.get('amount'))).quantize(Decimal('0.01'))
        quantity = int(data.get('quantity') or 1)
    except (InvalidOperation, TypeError, ValueError):
        return None, None, 'Enter a valid price and quantity.'
    if quantity < 1 or quantity > min(100, product['stock']):
        return None, None, f"You can ask for 1 to {min(100, product['stock'])} of this item."
    if amount > product['price']:
        return None, None, 'An offer must be lower than the listed price. You can already buy at the listed price.'
    if amount < product['price'] / 10:
        return None, None, 'That offer is too low to be taken seriously.'
    return amount, quantity, None


def _create_offer(con, conv, user, amount, quantity, previous=None, delivery_fee=None):
    """Insert the offer + its chat message; older pending offers on the same product are closed.

    `previous` is the offer being countered: the new one is about the same product and the same two sides.
    """
    about = previous or conv
    if previous:
        con.execute("UPDATE chat_offers SET status='countered', responded_at=NOW() WHERE id=%s", (previous['id'],))
        delivery_fee = previous['delivery_fee']                      # the delivery terms the trader set travel with the negotiation
    # One live offer per buyer and product: any older pending or unused accepted offer is closed (the database enforces this too).
    con.execute("UPDATE chat_offers SET status='withdrawn', responded_at=NOW() WHERE buyer_id=%s AND product_id=%s AND status IN ('pending','accepted') AND order_id IS NULL",
                (about['buyer_id'], about['product_id']))
    countered_by_buyer = bool(previous and (previous['buyer_countered'] or user['id'] == about['buyer_id']))   # a buyer's answer to an offer is his one counter
    offer = con.execute("INSERT INTO chat_offers(conversation_id,product_id,buyer_id,trader_id,made_by,amount,quantity,expires_at,delivery_fee,buyer_countered) "
                        "VALUES(%s,%s,%s,%s,%s,%s,%s,NOW() + %s * INTERVAL '1 hour',%s,%s) RETURNING id",
                        (conv['id'], about['product_id'], about['buyer_id'], about['trader_id'], user['id'], amount, quantity, cs.OFFER_HOURS, delivery_fee, countered_by_buyer)).fetchone()
    mid = cs.post_message(con, conv['id'], user['id'], 'offer', f'Offer: {_naira(amount)} × {quantity}', offer_id=offer['id'])
    cs.audit(con, user, 'offer_made', conversation_id=conv['id'], message_id=mid, detail={'offer_id': offer['id'], 'amount': float(amount), 'quantity': quantity})
    escrow_service.notify(con, _other_id(conv, user['id']), 'New offer', f'{_naira(amount)} × {quantity}', 'messages')
    return offer['id'], mid


@bp.post('/api/chat/conversations/<int:conversation_id>/offers')
@require_login
def make_offer(conversation_id):
    user = g.user
    if too_many_requests('chat-offer', 40, 3600):
        return _err(TOO_MANY_MESSAGE, 429)
    with db() as con:
        conv, _m = _load(con, conversation_id, user['id'])
        if not conv:
            return _err('Conversation not found.', 404)
        if conv['kind'] != 'direct' or not conv['product_id'] or conv['order_item_id']:
            return _err('Offers can only be made in a chat about a product.')
        guard = _sending_guard(con, user, conv)
        if guard:
            return guard
        if cs.offer_rate_exceeded(con, user['id']):
            return _err(TOO_MANY_MESSAGE, 429)
        data = _body()
        wanted = None
        try:
            wanted = int(data.get('product_id')) if data.get('product_id') not in (None, '') else None
        except (TypeError, ValueError):
            return _err('Choose a product.')
        if wanted and wanted != conv['product_id']:      # an offer on a product card shared earlier in this chat: that shop's product only, and it becomes the pinned one
            moved = con.execute('UPDATE chat_conversations c SET product_id=p.id FROM products p WHERE c.id=%s AND p.id=%s AND p.trader_id=c.trader_id AND p.is_active RETURNING c.product_id',
                                (conversation_id, wanted)).fetchone()
            if not moved:
                return _err('That product is not available from this shop.')
            conv = dict(conv, product_id=wanted)
        product = con.execute('SELECT id, price, stock, is_active FROM products WHERE id=%s FOR UPDATE', (conv['product_id'],)).fetchone()
        if not product or not product['is_active'] or product['stock'] < 1:
            return _err('This product is no longer available.')
        amount, quantity, problem = _offer_numbers(data, product)
        if problem:
            return _err(problem)
        offer_id, mid = _create_offer(con, conv, user, amount, quantity)
        return jsonify(message=cs.fetch_messages(con, conversation_id, user['id'], ids=[mid])[0])


@bp.post('/api/chat/offers/<int:offer_id>/respond')
@require_login
def respond_offer(offer_id):
    """The other person accepts, declines, or counters. Accepting lets the BUYER check out at that price for 48 hours."""
    user, data = g.user, _body()
    action = str(data.get('action', ''))
    if action not in ('accept', 'decline', 'counter'):
        return _err('Choose accept, decline or counter.')
    with db() as con:
        offer = con.execute('SELECT * FROM chat_offers WHERE id=%s FOR UPDATE', (offer_id,)).fetchone()
        conv, _m = _load(con, offer['conversation_id'], user['id']) if offer else (None, None)
        if not conv:
            return _err('Offer not found.', 404)
        guard = _sending_guard(con, user, conv)
        if guard:
            return guard
        if offer['made_by'] == user['id']:
            return _err('You made this offer. Wait for the other person, or withdraw it.')
        # A trader's own offer to a buyer is already "accepted" (the buyer can simply buy); the buyer may still decline or counter it.
        firm_offer = offer['status'] == 'accepted' and offer['made_by'] == offer['trader_id'] and user['id'] == offer['buyer_id'] and offer['order_id'] is None
        if not (offer['status'] == 'pending' or (firm_offer and action in ('decline', 'counter'))) \
                or con.execute('SELECT (%s < NOW()) AS lapsed', (offer['expires_at'],)).fetchone()['lapsed']:
            return _err('This offer is no longer open.')
        if action == 'counter' and user['id'] == offer['buyer_id'] and offer['buyer_countered']:
            return _err('You can counter only once. You can still accept, decline or buy at the last price.')
        product = con.execute('SELECT id, price, stock, is_active FROM products WHERE id=%s FOR UPDATE', (offer['product_id'],)).fetchone()
        offer_message = con.execute('SELECT id FROM chat_messages WHERE offer_id=%s ORDER BY id LIMIT 1', (offer_id,)).fetchone()
        if action == 'decline':
            con.execute("UPDATE chat_offers SET status='declined', responded_at=NOW() WHERE id=%s", (offer_id,))
            cs.post_message(con, conv['id'], None, 'system', f"Offer of {_naira(offer['amount'])} was declined.")
            escrow_service.notify(con, offer['made_by'], 'Offer declined', f"{_naira(offer['amount'])} × {offer['quantity']}", 'messages')
        elif action == 'accept':
            if not product or not product['is_active'] or product['stock'] < offer['quantity']:
                return _err('This product is no longer available in that quantity.')
            if offer['amount'] > product['price']:
                return _err('The listed price has dropped below this offer. Please make a new offer.')
            con.execute("UPDATE chat_offers SET status='accepted', responded_at=NOW(), expires_at=NOW() + %s * INTERVAL '1 hour' WHERE id=%s", (cs.OFFER_HOURS, offer_id))
            cs.post_message(con, conv['id'], None, 'system', f"Offer accepted: {_naira(offer['amount'])} × {offer['quantity']}. The buyer can now check out at this price for {cs.OFFER_HOURS} hours.", meta={'offer_id': offer_id})
            cs.audit(con, user, 'offer_accepted', conversation_id=conv['id'], detail={'offer_id': offer_id, 'amount': float(offer['amount']), 'quantity': offer['quantity']})
            escrow_service.notify(con, offer['made_by'], 'Offer accepted', f"{_naira(offer['amount'])} × {offer['quantity']}. You can buy it now.", 'messages')
        else:
            if not product or not product['is_active'] or product['stock'] < 1:
                return _err('This product is no longer available.')
            amount, quantity, problem = _offer_numbers(data, product)
            if problem:
                return _err(problem)
            _create_offer(con, conv, user, amount, quantity, previous=offer)
        if offer_message:
            cs.add_event(con, conv['id'], 'message', {'message_id': offer_message['id']})
        mid = offer_message['id'] if offer_message else None
        return jsonify(ok=True, message=cs.fetch_messages(con, conv['id'], user['id'], ids=[mid])[0] if mid else None)


@bp.post('/api/chat/conversations/<int:conversation_id>/trader-offer')
@require_login
def make_trader_offer(conversation_id):
    """The TRADER prices a product for this one buyer: price, quantity, delivery and how long it lasts. It is firm: the buyer can buy straight away."""
    user, data = g.user, _body()
    if too_many_requests('chat-trader-offer', 40, 3600):
        return _err(TOO_MANY_MESSAGE, 429)
    with db() as con:
        conv, _m = _load(con, conversation_id, user['id'])
        if not conv:
            return _err('Conversation not found.', 404)
        if conv['kind'] != 'direct' or conv['trader_id'] != user['id']:
            return _err('Only the trader can make this kind of offer, in a chat with a buyer.', 403)
        guard = _sending_guard(con, user, conv)
        if guard:
            return guard
        try:
            product_id = int(data.get('product_id') or conv['product_id'] or 0)
            hours = int(data.get('hours') or 48)
        except (TypeError, ValueError):
            return _err('Choose a product and a time frame.')
        if not 1 <= hours <= 24 * 14:
            return _err('Choose a time frame from 1 hour to 14 days.')
        product = con.execute('SELECT id, trader_id, price, stock, is_active, delivery_fee FROM products WHERE id=%s FOR UPDATE', (product_id,)).fetchone()
        if not product or product['trader_id'] != user['id'] or not product['is_active'] or product['stock'] < 1:
            return _err('Pick one of your own products that is in stock.')
        try:
            amount = Decimal(str(data.get('amount'))).quantize(Decimal('0.01'))
            quantity = int(data.get('quantity') or 1)
        except (InvalidOperation, TypeError, ValueError):
            return _err('Enter a valid price and quantity.')
        if quantity < 1 or quantity > min(100, product['stock']):
            return _err(f"Quantity can be 1 to {min(100, product['stock'])}.")
        if amount <= 0 or amount > product['price']:
            return _err('The special price cannot be higher than the listed price.')
        mode = str(data.get('delivery', 'default'))
        if mode == 'free':
            fee = Decimal('0.00')
        elif mode == 'fee':
            try:
                fee = Decimal(str(data.get('delivery_fee'))).quantize(Decimal('0.01'))
            except (InvalidOperation, TypeError, ValueError):
                return _err('Enter the delivery fee.')
            if fee <= 0 or fee > 1000000:
                return _err('The delivery fee must be more than 0 and at most 1,000,000.')
        else:
            fee = None                                                   # keep the product's own delivery setting
        con.execute("UPDATE chat_offers SET status='withdrawn', responded_at=NOW() WHERE buyer_id=%s AND product_id=%s AND status IN ('pending','accepted') AND order_id IS NULL",
                    (conv['buyer_id'], product['id']))
        offer = con.execute("INSERT INTO chat_offers(conversation_id,product_id,buyer_id,trader_id,made_by,amount,quantity,status,expires_at,delivery_fee) "
                            "VALUES(%s,%s,%s,%s,%s,%s,%s,'accepted',NOW() + %s * INTERVAL '1 hour',%s) RETURNING id",
                            (conv['id'], product['id'], conv['buyer_id'], user['id'], user['id'], amount, quantity, hours, fee)).fetchone()
        mid = cs.post_message(con, conv['id'], user['id'], 'offer', f'Special offer: {_naira(amount)} × {quantity}', offer_id=offer['id'])
        cs.audit(con, user, 'trader_offer_made', conversation_id=conv['id'], message_id=mid,
                 detail={'offer_id': offer['id'], 'amount': float(amount), 'quantity': quantity, 'hours': hours})
        escrow_service.notify(con, conv['buyer_id'], 'A special offer for you', f'{_naira(amount)} × {quantity}. Open the chat to buy it.', 'messages')
        return jsonify(message=cs.fetch_messages(con, conversation_id, user['id'], ids=[mid])[0])


@bp.post('/api/chat/offers/<int:offer_id>/withdraw')
@require_login
def withdraw_offer(offer_id):
    user = g.user
    with db() as con:
        offer = con.execute('SELECT * FROM chat_offers WHERE id=%s FOR UPDATE', (offer_id,)).fetchone()
        if not offer or offer['made_by'] != user['id']:
            return _err('Offer not found.', 404)
        if offer['status'] not in ('pending', 'accepted'):
            return _err('This offer can no longer be withdrawn.')
        con.execute("UPDATE chat_offers SET status='withdrawn', responded_at=NOW() WHERE id=%s", (offer_id,))
        msg = con.execute('SELECT id FROM chat_messages WHERE offer_id=%s ORDER BY id LIMIT 1', (offer_id,)).fetchone()
        if msg:
            cs.add_event(con, offer['conversation_id'], 'message', {'message_id': msg['id']})
    return jsonify(ok=True)


@bp.get('/api/chat/offers/mine')
@require_login
def my_usable_offers():
    """Accepted offers the buyer can still check out with (used by the cart)."""
    with db() as con:
        rows = con.execute("""SELECT o.id, o.product_id, o.amount, o.quantity, o.expires_at, p.name, p.image, p.price, p.trader_id, COALESCE(o.delivery_fee, p.delivery_fee) AS delivery_fee, o.made_by FROM chat_offers o JOIN products p ON p.id=o.product_id
                              WHERE o.buyer_id=%s AND o.status='accepted' AND o.expires_at > NOW() AND o.order_id IS NULL ORDER BY o.id DESC""", (g.user['id'],)).fetchall()
    return jsonify(offers=[{'id': r['id'], 'product_id': r['product_id'], 'name': r['name'], 'image': r['image'], 'amount': float(r['amount']), 'list_price': float(r['price']),
                            'quantity': r['quantity'], 'expires_at': iso(r['expires_at']), 'trader_id': r['trader_id'], 'delivery_fee': float(r['delivery_fee']), 'only_for_you': r['made_by'] == r['trader_id']} for r in rows])


# ----------------------------------------------------------------------------- block / report
@bp.get('/api/chat/blocks')
@require_login
def list_blocks():
    with db() as con:
        rows = con.execute('SELECT u.id, u.username, u.first_name, u.store_name FROM chat_blocks b JOIN users u ON u.id=b.blocked_id WHERE b.blocker_id=%s ORDER BY b.created_at DESC', (g.user['id'],)).fetchall()
    return jsonify(blocked=[{'id': r['id'], 'username': r['username'], 'name': r['store_name'] or r['first_name']} for r in rows])


@bp.post('/api/chat/blocks')
@require_login
def block_user():
    user = g.user
    try:
        target = int(_body().get('user_id'))
    except (TypeError, ValueError):
        return _err('Choose who to block.')
    if target == user['id']:
        return _err("You can't block yourself.")
    with db() as con:
        if not con.execute('SELECT 1 FROM users WHERE id=%s', (target,)).fetchone():
            return _err('Person not found.', 404)
        con.execute('INSERT INTO chat_blocks(blocker_id,blocked_id) VALUES(%s,%s) ON CONFLICT DO NOTHING', (user['id'], target))
        cs.audit(con, user, 'user_blocked', target_user_id=target)
    return jsonify(message='Blocked. They can no longer message you.')


@bp.delete('/api/chat/blocks/<int:target>')
@require_login
def unblock_user(target):
    with db() as con:
        con.execute('DELETE FROM chat_blocks WHERE blocker_id=%s AND blocked_id=%s', (g.user['id'], target))
        cs.audit(con, g.user, 'user_unblocked', target_user_id=target)
    return jsonify(message='Unblocked.')


@bp.post('/api/chat/report')
@require_login
def report():
    user, data = g.user, _body()
    reason = str(data.get('reason', ''))
    if reason not in cs.REPORT_REASONS:
        return _err('Choose a reason for the report.')
    details = _clean(data.get('details'), 500)
    try:
        conversation_id = int(data.get('conversation_id'))
        message_id = int(data['message_id']) if data.get('message_id') not in (None, '') else None
    except (TypeError, ValueError):
        return _err('Choose what to report.')
    with db() as con:
        conv, _m = _load(con, conversation_id, user['id'])
        if not conv or conv['kind'] != 'direct':
            return _err('Conversation not found.', 404)
        if cs.report_rate_exceeded(con, user['id']):
            return _err(TOO_MANY_MESSAGE, 429)
        reported = _other_id(conv, user['id'])
        if message_id:
            msg = con.execute('SELECT sender_id FROM chat_messages WHERE id=%s AND conversation_id=%s', (message_id, conversation_id)).fetchone()
            if not msg:
                return _err('Message not found.', 404)
            reported = msg['sender_id'] or reported
        row = con.execute('INSERT INTO chat_reports(conversation_id,message_id,reporter_id,reported_id,reason,details) VALUES(%s,%s,%s,%s,%s,%s) RETURNING id',
                          (conversation_id, message_id, user['id'], reported, reason, details)).fetchone()
        cs.audit(con, user, 'report_filed', conversation_id=conversation_id, message_id=message_id, target_user_id=reported, detail={'report_id': row['id'], 'reason': reason})
        escrow_service.notify_admins(con, 'Chat report', f'A chat was reported for {reason}.', 'admin')
    return jsonify(message='Thank you. The team will review this chat. You can also block this person.')


# ----------------------------------------------------------------------------- AI helpers
@bp.post('/api/chat/messages/<int:message_id>/translate')
@require_login
def translate_message(message_id):
    user, target = g.user, str(_body().get('target') or '')
    if target not in cs.LANGUAGES:
        return _err('Choose a language.')
    with db() as con:
        row = con.execute('SELECT id, conversation_id, kind, body, deleted_at FROM chat_messages WHERE id=%s', (message_id,)).fetchone()
        conv, member = _load(con, row['conversation_id'], user['id']) if row else (None, None)
        if not conv or row['deleted_at'] or row['kind'] != 'text' or row['id'] <= member['hidden_before_id']:
            return _err('Message not found.', 404)
        cached = con.execute('SELECT text FROM chat_translations WHERE message_id=%s AND lang=%s', (message_id, target)).fetchone()
        if cached:
            return jsonify(text=cached['text'], language=cs.LANGUAGES[target])
    if too_many_requests('chat-translate', 80, 3600):
        return _err(TOO_MANY_MESSAGE, 429)
    try:
        text = ai_service.translate(row['body'], cs.LANGUAGES[target])
    except ai_service.AIUnavailable as error:
        return _err(str(error), 503)
    with db() as con:
        con.execute('INSERT INTO chat_translations(message_id,lang,text) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING', (message_id, target, text))
    return jsonify(text=text, language=cs.LANGUAGES[target])


@bp.get('/api/chat/conversations/<int:conversation_id>/suggestions')
@require_login
def suggestions(conversation_id):
    user = g.user
    with db() as con:
        conv, member = _load(con, conversation_id, user['id'])
        if not conv:
            return _err('Conversation not found.', 404)
        if not cs.get_settings(con, user['id'])['smart_replies'] or conv['kind'] != 'direct':
            return jsonify(suggestions=[], source='off')
        rows = con.execute("SELECT sender_id, body FROM chat_messages WHERE conversation_id=%s AND kind='text' AND deleted_at IS NULL AND id > %s AND NOT (%s::bigint = ANY(hidden_for)) ORDER BY id DESC LIMIT 8", (conversation_id, member['hidden_before_id'], user['id'])).fetchall()
    rows = list(reversed(rows))
    if not rows or rows[-1]['sender_id'] == user['id']:
        return jsonify(suggestions=[], source='none')
    role = 'trader' if user['id'] == conv['trader_id'] else 'buyer'
    if ai_service.enabled() and not too_many_requests('chat-smart', 120, 3600):
        try:
            return jsonify(suggestions=ai_service.smart_replies([('me' if r['sender_id'] == user['id'] else 'them', r['body']) for r in rows], role), source='ai')
        except ai_service.AIUnavailable:
            pass
    return jsonify(suggestions=ai_service.quick_replies(rows[-1]['body'], role), source='rules')


@bp.post('/api/chat/assistant')
@require_login
def assistant():
    if too_many_requests('chat-assistant', 30, 3600):
        return _err(TOO_MANY_MESSAGE, 429)
    history = _body().get('messages')
    if not isinstance(history, list):
        return _err('Ask a question first.')
    try:
        return jsonify(reply=ai_service.assistant([t for t in history if isinstance(t, dict)]))
    except ai_service.AIUnavailable as error:
        return _err(str(error), 503)


# ----------------------------------------------------------------------------- voice / video call signalling
@bp.post('/api/chat/conversations/<int:conversation_id>/call')
@require_login
def call(conversation_id):
    """Relay call setup between the two people (WebRTC carries the sound and picture directly between their devices)."""
    user, data = g.user, _body()
    action = str(data.get('action', ''))
    if action not in ('invite', 'accept', 'decline', 'cancel', 'end', 'signal', 'busy'):
        return _err('Unknown call action.')
    call_id = str(data.get('call_id') or '')[:40]
    with db() as con:
        conv, _m = _load(con, conversation_id, user['id'])
        if not conv or conv['kind'] != 'direct':
            return _err('Conversation not found.', 404)
        guard = _sending_guard(con, user, conv)
        if guard:
            return guard
        other = _other_id(conv, user['id'])
        kind = 'video' if data.get('kind') == 'video' else 'voice'
        if action == 'invite':
            if cs.call_rate_exceeded(con, user['id']):
                return _err(TOO_MANY_MESSAGE, 429)
            call_id = secrets.token_hex(8)
            cs.audit(con, user, 'call_started', conversation_id=conversation_id, target_user_id=other, detail={'kind': kind, 'call_id': call_id})
        elif not re.fullmatch(r'[0-9a-f]{16}', call_id):
            return _err('Invalid call.')
        payload = {'call_id': call_id, 'action': action, 'kind': kind, 'from': user['id']}
        if action == 'signal':
            signal = data.get('data')
            if not isinstance(signal, dict) or signal.get('type') not in ('offer', 'answer', 'candidate') or len(str(signal)) > 12000:
                return _err('Invalid call data.')
            payload['data'] = {k: signal[k] for k in ('type', 'sdp', 'candidate', 'sdpMid', 'sdpMLineIndex') if k in signal}
        if action in ('decline', 'cancel', 'end', 'busy'):
            outcome = {'decline': 'declined', 'cancel': 'missed', 'busy': 'missed', 'end': 'ended'}[action]
            duration = max(0, min(int(data.get('duration') or 0), 6 * 3600)) if str(data.get('duration') or '0').isdigit() else 0
            if outcome == 'ended' and duration == 0:
                outcome = 'missed'
            if not con.execute("SELECT 1 FROM chat_messages WHERE conversation_id=%s AND kind='call' AND meta->>'call_id'=%s", (conversation_id, call_id)).fetchone():
                label = {'ended': f'{kind.capitalize()} call · {duration // 60}:{duration % 60:02d}', 'missed': f'Missed {kind} call', 'declined': f'{kind.capitalize()} call declined'}[outcome]
                caller = data.get('caller_id')
                cs.post_message(con, conversation_id, user['id'], 'call', label, meta={'call_id': call_id, 'kind': kind, 'outcome': outcome, 'duration': duration})
        cs.add_event(con, conversation_id, 'call', payload, to_user_id=other)
    return jsonify(call_id=call_id)
