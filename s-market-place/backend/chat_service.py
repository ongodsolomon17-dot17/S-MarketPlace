"""Building blocks for the built-in chat: safety checks, file checks, audit log, messages and events.

Nothing here talks to the browser. Routes are in routes/chat.py (members) and routes/chat_admin.py (admin).
"""
import io
import json
import re
from datetime import datetime, timezone
from decimal import Decimal

import config
from helpers import iso

MESSAGE_MAX = 2000
EDIT_MINUTES = 15
ONLINE_SECONDS = 60
TYPING_SECONDS = 6
OFFER_HOURS = 48
IMAGE_MAX_BYTES = 5 * 1024 * 1024
VOICE_MAX_BYTES = 1_500_000
VOICE_MAX_SECONDS = 120
BLOCK_SCORE = 70            # a message scoring this or more is refused as spam
FLAG_SCORE = 40             # ...and from this score it is delivered but flagged for the admin
REPORT_REASONS = {'spam', 'scam', 'harassment', 'inappropriate', 'fake', 'other'}
LANGUAGES = {'en': 'English', 'pcm': 'Nigerian Pidgin', 'ha': 'Hausa', 'yo': 'Yoruba', 'ig': 'Igbo',
             'fr': 'French', 'es': 'Spanish', 'ar': 'Arabic', 'zh': 'Chinese'}


class ChatFileError(ValueError):
    """A picture or voice recording that is not allowed (the message is safe to show the member)."""


# ============================================================================= audit log
def audit(con, user, action, *, conversation_id=None, message_id=None, target_user_id=None, detail=None):
    """Write one line to the audit log. `user` is the acting member/admin, or None for the system."""
    role = 'system' if not user else ('admin' if user.get('is_admin') else user.get('role', ''))
    con.execute(
        'INSERT INTO chat_audit_log(actor_id,actor_role,action,conversation_id,message_id,target_user_id,detail) VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb)',
        (user['id'] if user else None, role, action, conversation_id, message_id, target_user_id, json.dumps(detail or {})))


# ============================================================================= who may chat
def active_restriction(con, user_id):
    return con.execute('SELECT banned_until, reason FROM chat_restrictions WHERE user_id=%s AND banned_until > NOW()', (user_id,)).fetchone()


def is_blocked(con, a, b):
    """True when either person has blocked the other."""
    return con.execute('SELECT 1 FROM chat_blocks WHERE (blocker_id=%s AND blocked_id=%s) OR (blocker_id=%s AND blocked_id=%s) LIMIT 1',
                       (a, b, b, a)).fetchone() is not None


def get_settings(con, user_id):
    row = con.execute('SELECT show_online, read_receipts, allow_new_chats, smart_replies, translate_to FROM chat_settings WHERE user_id=%s', (user_id,)).fetchone()
    return dict(row) if row else {'show_online': True, 'read_receipts': True, 'allow_new_chats': True, 'smart_replies': True, 'translate_to': ''}


# ============================================================================= rate limits (counted in the database, so every server process agrees)
def _count(con, sql, params):
    return con.execute(sql, params).fetchone()['n']


def message_rate_exceeded(con, user_id):
    per_minute = _count(con, "SELECT COUNT(*)::int AS n FROM chat_messages WHERE sender_id=%s AND is_staff=FALSE AND kind<>'system' AND created_at > NOW() - INTERVAL '1 minute'", (user_id,))
    per_hour = _count(con, "SELECT COUNT(*)::int AS n FROM chat_messages WHERE sender_id=%s AND is_staff=FALSE AND kind<>'system' AND created_at > NOW() - INTERVAL '1 hour'", (user_id,))
    return per_minute >= 25 or per_hour >= 300


def conversation_rate_exceeded(con, user_id):
    return _count(con, "SELECT COUNT(*)::int AS n FROM chat_conversations WHERE buyer_id=%s AND kind='direct' AND created_at > NOW() - INTERVAL '1 hour'", (user_id,)) >= 15


def upload_rate_exceeded(con, user_id):
    return _count(con, "SELECT COUNT(*)::int AS n FROM chat_messages WHERE sender_id=%s AND kind IN ('image','voice') AND created_at > NOW() - INTERVAL '1 hour'", (user_id,)) >= 40


def report_rate_exceeded(con, user_id):
    return _count(con, "SELECT COUNT(*)::int AS n FROM chat_reports WHERE reporter_id=%s AND created_at > NOW() - INTERVAL '1 hour'", (user_id,)) >= 10


def offer_rate_exceeded(con, user_id):
    return _count(con, "SELECT COUNT(*)::int AS n FROM chat_offers WHERE made_by=%s AND created_at > NOW() - INTERVAL '1 hour'", (user_id,)) >= 20


def call_rate_exceeded(con, user_id):
    return _count(con, "SELECT COUNT(*)::int AS n FROM chat_audit_log WHERE actor_id=%s AND action='call_started' AND created_at > NOW() - INTERVAL '10 minutes'", (user_id,)) >= 12


# ============================================================================= spam detection
_LINK = re.compile(r'(?:https?://\S+|www\.\S+|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|net|org|ng|io|co|me|app|ly|link|xyz|site|top|club|shop|store)\b\S*)', re.IGNORECASE)
_PHONE = re.compile(r'(?:\+?\d[\s().-]*){9,}')
_EMAIL = re.compile(r'[\w.+-]+@[\w-]+\.[\w.-]+')
_OFF_PLATFORM = re.compile(
    r"\b(pay\s+(me\s+)?(outside|directly)|send\s+(the\s+)?money|transfer\s+to\s+my|western\s+union|bitcoin|crypto|gift\s?cards?|"
    r"whats\s?app\s+me|call\s+me\s+on|dm\s+me\s+on|text\s+me\s+on|telegram|outside\s+(the\s+)?(app|platform|site))\b", re.IGNORECASE)


def spam_check(con, user, text):
    """Score a text message 0-100 and say why. Heuristics only: they catch the obvious, and the admin reviews what gets flagged."""
    text = (text or '').strip()
    score, reasons = 0, []
    links = len(_LINK.findall(text))
    if links:
        score += 25 * min(links, 3); reasons.append('link')
    if _PHONE.search(text) or _EMAIL.search(text):
        score += 20; reasons.append('contact_details')
    if _OFF_PLATFORM.search(text):
        score += 35; reasons.append('off_platform_payment')
    letters = [c for c in text if c.isalpha()]
    if len(letters) >= 12 and sum(c.isupper() for c in letters) / len(letters) > 0.8:
        score += 15; reasons.append('shouting')
    if re.search(r'(.)\1{9,}', text):
        score += 20; reasons.append('repeated_characters')
    if text:
        same = _count(con, "SELECT COUNT(*)::int AS n FROM chat_messages WHERE sender_id=%s AND kind='text' AND body=%s AND created_at > NOW() - INTERVAL '10 minutes'", (user['id'], text))
        if same >= 2:
            score += 70; reasons.append('duplicate')      # the same text a third time within 10 minutes
        blast = _count(con, "SELECT COUNT(DISTINCT conversation_id)::int AS n FROM chat_messages WHERE sender_id=%s AND kind='text' AND body=%s AND created_at > NOW() - INTERVAL '1 hour'", (user['id'], text))
        if blast >= 3:
            score += 50; reasons.append('sent_to_many')
    if links and con.execute("SELECT 1 FROM users WHERE id=%s AND created_at > NOW() - INTERVAL '24 hours'", (user['id'],)).fetchone():
        score += 20; reasons.append('new_account_link')
    return min(score, 100), reasons


# ============================================================================= file validation
def validate_image(data):
    """Check a picture the way a stranger's upload should be checked. Returns (clean_bytes, mime_type).

    The file must really be a JPEG/PNG/WebP, a sensible size, and it is re-encoded: that removes hidden data
    such as location details in the camera information and anything appended to the end of the file.
    """
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = 40_000_000
    if not data:
        raise ChatFileError('Choose a picture first.')
    if len(data) > IMAGE_MAX_BYTES:
        raise ChatFileError('Pictures can be 5 MB at most.')
    try:
        probe = Image.open(io.BytesIO(data)); probe.verify()
        image = Image.open(io.BytesIO(data)); image.load()
    except Exception:    # noqa: BLE001  (any decoder error means: not a usable picture)
        raise ChatFileError('That file is not a valid picture.')
    kinds = {'JPEG': 'image/jpeg', 'PNG': 'image/png', 'WEBP': 'image/webp'}
    if image.format not in kinds:
        raise ChatFileError('Only JPEG, PNG or WebP pictures are allowed.')
    width, height = image.size
    if width < 1 or height < 1 or max(width, height) > 8000:
        raise ChatFileError('That picture is too large in size.')
    image = ImageOps.exif_transpose(image)
    out = io.BytesIO()
    if image.format == 'JPEG' or kinds[probe.format] == 'image/jpeg':
        image.convert('RGB').save(out, 'JPEG', quality=85, optimize=True)
    elif kinds[probe.format] == 'image/png':
        image.save(out, 'PNG', optimize=True)
    else:
        image.save(out, 'WEBP', quality=85)
    return out.getvalue(), kinds[probe.format]


def validate_voice(data, claimed_seconds):
    """Check a voice recording by its first bytes (not by its name). Returns (mime_type, seconds)."""
    if not data:
        raise ChatFileError('The recording is empty.')
    if len(data) > VOICE_MAX_BYTES:
        raise ChatFileError('Voice messages can be about 2 minutes at most.')
    head = data[:16]
    if head[:4] == b'\x1aE\xdf\xa3':
        mime = 'audio/webm'
    elif head[:4] == b'OggS':
        mime = 'audio/ogg'
    elif head[4:8] == b'ftyp':
        mime = 'audio/mp4'
    elif head[:3] == b'ID3' or head[:2] in (b'\xff\xfb', b'\xff\xf3', b'\xff\xf2'):
        mime = 'audio/mpeg'
    else:
        raise ChatFileError('That is not a supported voice recording.')
    try:
        seconds = int(claimed_seconds)
    except (TypeError, ValueError):
        seconds = 0
    return mime, max(1, min(seconds or 1, VOICE_MAX_SECONDS))


def upload_chat_file(data, mime, kind):
    """Send a CHECKED file to Cloudinary and return its https address. (Tests replace this function.)"""
    import cloudinary.uploader
    result = cloudinary.uploader.upload(io.BytesIO(data), folder='s-market-place/chat', resource_type='image' if kind == 'image' else 'video',
                                        use_filename=False, unique_filename=True, overwrite=False)
    url = result['secure_url']
    if not url.startswith('https://'):
        raise ChatFileError('The file could not be stored. Please try again.')
    return url


# ============================================================================= presence / names
def touch_presence(con, user_id):
    con.execute('INSERT INTO chat_presence(user_id,last_seen) VALUES(%s,NOW()) ON CONFLICT (user_id) DO UPDATE SET last_seen=NOW() '
                'WHERE chat_presence.last_seen < NOW() - INTERVAL \'15 seconds\'', (user_id,))


def party(con, viewer_id, other_id):
    """How `viewer` sees the other person. Online / last seen is shown only if BOTH have it switched on."""
    row = con.execute(
        """SELECT u.id, u.username, u.first_name, u.last_name, u.store_name, u.role, u.profile_image, u.is_verified,
                  p.last_seen, COALESCE(s.show_online, TRUE) AS show_online
           FROM users u LEFT JOIN chat_presence p ON p.user_id=u.id LEFT JOIN chat_settings s ON s.user_id=u.id WHERE u.id=%s""", (other_id,)).fetchone()
    if not row:
        return None
    mine = get_settings(con, viewer_id)['show_online']
    seen = row['last_seen']
    visible = bool(row['show_online'] and mine and seen)
    online = visible and (datetime.now(timezone.utc) - seen).total_seconds() < ONLINE_SECONDS
    return {'id': row['id'], 'username': row['username'], 'role': row['role'], 'is_verified': bool(row['is_verified']),
            'name': (row['store_name'] if row['role'] == 'trader' and row['store_name'] else (row['first_name'] + ' ' + (row['last_name'] or '')[:1] + '.').strip()),
            'profile_image': row['profile_image'], 'online': online if visible else None, 'last_seen': iso(seen) if visible and not online else None}


# ============================================================================= messages
_MESSAGE_SQL = """
    SELECT m.id, m.conversation_id, m.sender_id, m.is_staff, m.kind, m.body, m.file_url, m.file_type, m.file_size, m.duration_sec,
           m.reply_to_id, m.offer_id, m.meta, m.edited_at, m.deleted_at, m.created_at, m.flagged,
           r.body AS r_body, r.kind AS r_kind, r.sender_id AS r_sender, r.deleted_at AS r_deleted,
           o.amount AS o_amount, o.quantity AS o_quantity, o.status AS o_status, o.made_by AS o_made_by, o.expires_at AS o_expires, o.product_id AS o_product,
           o.created_at AS o_created, (o.expires_at < NOW()) AS o_lapsed, o.buyer_id AS o_buyer, op.name AS o_name, op.price AS o_list,
           COALESCE(o.delivery_fee, op.delivery_fee) AS o_dfee, o.buyer_countered AS o_bc, o.trader_id AS o_trader
    FROM chat_messages m
    LEFT JOIN chat_messages r ON r.id = m.reply_to_id
    LEFT JOIN chat_offers o ON o.id = m.offer_id
    LEFT JOIN products op ON op.id = o.product_id
"""
_KIND_LABEL = {'image': '📷 Photo', 'voice': '🎤 Voice message', 'offer': '💰 Offer', 'call': '📞 Call', 'system': ''}


def preview_text(kind, body, deleted=False):
    """The short grey line under a conversation name."""
    if deleted:
        return 'This message was deleted'
    if kind in ('image', 'voice'):
        return _KIND_LABEL[kind]
    return (body or _KIND_LABEL.get(kind, ''))[:80]

_BANK_DETAILS = re.compile(
    r"(\b(account|acct|a/c)\b[^\d]{0,25}\d{10}\b)|(\b\d{10}\b[^\d]{0,20}\b(gtb|gtbank|zenith|access|uba|first\s?bank|fcmb|opay|palmpay|kuda|moniepoint|sterling|wema|union)\b)", re.IGNORECASE)


def safety_notice(text):
    """'off_platform' when a message tries to move payment outside STECH MART (so the browser can show a gentle warning to both people)."""
    text = text or ''
    return 'off_platform' if (_OFF_PLATFORM.search(text) or _BANK_DETAILS.search(text)) else ''


def public_message(row, viewer_id, staff_view=False, show_flags=False):
    """One message, shaped for the browser."""
    deleted = row['deleted_at'] is not None
    mine = (row['is_staff'] if staff_view else (row['sender_id'] == viewer_id and not row['is_staff']))
    out = {'id': row['id'], 'conversation_id': row['conversation_id'], 'sender_id': row['sender_id'], 'mine': bool(mine),
           'is_staff': bool(row['is_staff']), 'kind': row['kind'], 'body': '' if deleted else row['body'],
           'file_url': '' if deleted else row['file_url'], 'file_type': row['file_type'], 'duration': row['duration_sec'],
           'meta': row['meta'] or {}, 'edited': row['edited_at'] is not None, 'deleted': deleted, 'created_at': iso(row['created_at']),
           'reply_to': None, 'offer': None}
    if row['reply_to_id']:
        out['reply_to'] = {'id': row['reply_to_id'], 'sender_id': row['r_sender'], 'kind': row['r_kind'],
                           'body': preview_text(row['r_kind'], row['r_body'], row['r_deleted'] is not None), 'deleted': row['r_deleted'] is not None}
    if row['offer_id'] and row['o_amount'] is not None and not deleted:
        status = row['o_status']
        if status in ('pending', 'accepted') and row['o_lapsed']:
            status = 'expired'
        out['offer'] = {'id': row['offer_id'], 'amount': float(row['o_amount']), 'quantity': row['o_quantity'], 'status': status,
                        'made_by': row['o_made_by'], 'product_id': row['o_product'], 'expires_at': iso(row['o_expires']),
                        'buyer_id': row['o_buyer'], 'product_name': row['o_name'], 'list_price': float(row['o_list']) if row['o_list'] is not None else None,
                        'delivery_fee': float(row['o_dfee'] or 0), 'buyer_countered': bool(row['o_bc']), 'trader_id': row['o_trader']}
    if row['kind'] == 'text' and not deleted:
        notice = safety_notice(row['body'])
        if notice:
            out['safety'] = notice
    if show_flags:
        out['flagged'] = bool(row['flagged'])
    return out


def fetch_messages(con, conversation_id, viewer_id, *, before=None, ids=None, limit=40, floor=0, staff_view=False, show_flags=False):
    """Newest-first page (returned oldest-first) or specific message ids."""
    if ids is not None:
        if not ids:
            return []
        rows = con.execute(_MESSAGE_SQL + ' WHERE m.id = ANY(%s) AND m.conversation_id=%s AND NOT (%s::bigint = ANY(m.hidden_for)) ORDER BY m.id', (list(ids), conversation_id, viewer_id)).fetchall()
    else:
        rows = con.execute(_MESSAGE_SQL + ' WHERE m.conversation_id=%s AND m.id > %s AND (%s::bigint IS NULL OR m.id < %s) AND NOT (%s::bigint = ANY(m.hidden_for)) ORDER BY m.id DESC LIMIT %s',
                           (conversation_id, floor, before, before, viewer_id, limit)).fetchall()
        rows = list(reversed(rows))
    return [public_message(r, viewer_id, staff_view, show_flags) for r in rows]


def fetch_messages_any(con, ids, viewer_id):
    """Messages by id across conversations (used by sync); the caller has already checked the member belongs to them."""
    if not ids:
        return []
    rows = con.execute(_MESSAGE_SQL + ' WHERE m.id = ANY(%s) ORDER BY m.id', (list(ids),)).fetchall()
    return [public_message(r, viewer_id) for r in rows]


def post_message(con, conversation_id, sender_id, kind, body='', *, is_staff=False, file_url='', file_type='', file_size=0, duration=0,
                 reply_to_id=None, offer_id=None, meta=None, spam_score=0, flagged=False):
    """Insert a message, move the conversation's 'last message', and queue the event the other side will pick up."""
    row = con.execute(
        """INSERT INTO chat_messages(conversation_id,sender_id,is_staff,kind,body,file_url,file_type,file_size,duration_sec,reply_to_id,offer_id,meta,spam_score,flagged)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING id""",
        (conversation_id, sender_id, is_staff, kind, body, file_url, file_type, file_size, duration, reply_to_id, offer_id, json.dumps(meta or {}), spam_score, flagged)).fetchone()
    mid = row['id']
    con.execute('UPDATE chat_conversations SET last_message_id=%s, last_message_at=NOW(), last_preview=%s WHERE id=%s',
                (mid, preview_text(kind, body), conversation_id))
    add_event(con, conversation_id, 'message', {'message_id': mid})
    return mid


def add_event(con, conversation_id, type_, payload, to_user_id=None):
    con.execute('INSERT INTO chat_events(conversation_id,to_user_id,type,payload) VALUES(%s,%s,%s,%s::jsonb)', (conversation_id, to_user_id, type_, json.dumps(payload)))
    if type_ == 'message':      # keep the table small: events older than a day are no longer needed
        con.execute("DELETE FROM chat_events WHERE created_at < NOW() - INTERVAL '1 day' AND id % 50 = 0")


def order_item_event(con, item_id, text, meta=None):
    """A system line (payment, delivery ...) in the conversation tied to this order line, if the buyer and trader have one."""
    conv = con.execute(
        """SELECT c.id FROM chat_conversations c, order_items oi JOIN orders o ON o.id=oi.order_id
           WHERE oi.id=%s AND c.kind='direct'
             AND LEAST(c.buyer_id, c.trader_id) = LEAST(o.buyer_id, oi.trader_id)
             AND GREATEST(c.buyer_id, c.trader_id) = GREATEST(o.buyer_id, oi.trader_id)""", (item_id,)).fetchone()
    if conv:
        post_message(con, conv['id'], None, 'system', text, meta=dict(meta or {}, order_item_id=item_id))


def unread_by_conversation(con, user_id):
    rows = con.execute(
        """SELECT cm.conversation_id AS id, COUNT(m.id)::int AS n
           FROM chat_members cm JOIN chat_messages m ON m.conversation_id = cm.conversation_id
            AND m.id > cm.last_read_id AND m.id > cm.hidden_before_id AND m.deleted_at IS NULL AND NOT (cm.user_id = ANY(m.hidden_for))
            AND (m.sender_id IS DISTINCT FROM cm.user_id OR m.is_staff)
           WHERE cm.user_id=%s GROUP BY cm.conversation_id""", (user_id,)).fetchall()
    return {r['id']: r['n'] for r in rows}


def safe_order_event(con, item_id, text, meta=None):
    """Like order_item_event, but a problem in the chat can never break a payment or a delivery update."""
    try:
        with con.transaction():
            order_item_event(con, item_id, text, meta)
    except Exception:    # noqa: BLE001
        import logging
        logging.getLogger(__name__).exception('Chat order event failed')
