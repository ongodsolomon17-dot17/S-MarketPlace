"""Shop profiles, followers and buyer ratings.

* A shop page shows the trader's stats (live products, followers, items sold), their star rating and a
  "Verified" badge. The badge is given only by the superadmin (see routes/admin.py).
* Anyone signed in can follow a shop.
* A buyer can rate a trader ONCE per order line, and only after confirming they received the item
  (that is when the escrow money is released), so ratings always come from real purchases.
"""
from flask import Blueprint, g, jsonify, request

import re

import countries
import escrow_service
from auth import current_user, require_login, require_role
from database import db
from routes.discovery import links_for, record_visit
from helpers import (TOO_MANY_MESSAGE, int_arg, iso, json_body, too_many_requests)
from routes.trader_tools import public_chat_settings, public_vacation

bp = Blueprint('community', __name__)


def _trader(con, username):
    return con.execute(
        """SELECT id, username, first_name, last_name, store_name, store_description, profile_image,
                  bio, banner_image, is_verified, created_at, shop_hashtags, vacation_on, vacation_until, vacation_message FROM users WHERE role='trader' AND LOWER(username)=LOWER(%s)""",
        (username,)).fetchone()


def _stats(con, trader_id):
    """The numbers shown on a shop page and on the trader's own dashboard."""
    return con.execute(
        """SELECT
             (SELECT COUNT(*) FROM products WHERE trader_id=%(t)s AND is_active AND stock > 0)::int AS products,
             (SELECT COUNT(*) FROM follows WHERE trader_id=%(t)s)::int AS followers,
             (SELECT COUNT(*) FROM product_likes l JOIN products p ON p.id = l.product_id
                WHERE p.trader_id=%(t)s AND p.deleted_at IS NULL)::int AS likes,
             (SELECT COALESCE(SUM(quantity), 0) FROM order_items
                WHERE trader_id=%(t)s AND escrow_status='released')::int AS sold,
             (SELECT ROUND(AVG(stars)::numeric, 1) FROM trader_ratings WHERE trader_id=%(t)s) AS rating,
             (SELECT COUNT(*) FROM trader_ratings WHERE trader_id=%(t)s)::int AS rating_count""",
        {'t': trader_id}).fetchone()


# ----------------------------------------------------------------------------- a shop's public profile
@bp.get('/api/shops/<username>')
def shop_profile(username):
    me = current_user()
    with db() as con:
        trader = _trader(con, username)
        if not trader:
            return jsonify(error='This shop was not found.'), 404
        stats = _stats(con, trader['id'])
        following = bool(me and con.execute('SELECT 1 FROM follows WHERE follower_id=%s AND trader_id=%s',
                                            (me['id'], trader['id'])).fetchone())
        chat_mode, chat_url = public_chat_settings(con, trader['id'])
        links = links_for(con, trader['id'])
        if not (me and me['id'] == trader['id']):
            record_visit(con, trader['id'])                     # a shop profile visit (a counter only)
    return jsonify(shop={
        'links': links,
        'username': trader['username'],
        'store_name': trader['store_name'] or f"{trader['first_name']} {trader['last_name']}",
        'store_description': trader['store_description'], 'hashtags': list(trader['shop_hashtags'] or []),
        'profile_image': trader['profile_image'],
        'bio': trader['bio'], 'banner_image': trader['banner_image'], 'likes': stats['likes'],
        'is_verified': bool(trader['is_verified']),
        'joined': iso(trader['created_at']),
        'products': stats['products'], 'followers': stats['followers'], 'sold': stats['sold'],
        'rating': float(stats['rating']) if stats['rating'] is not None else None,
        'rating_count': stats['rating_count'],
        'following': following,
        'is_mine': bool(me and me['id'] == trader['id']),
        'chat_mode': chat_mode, 'chat_url': chat_url,
        'vacation': public_vacation(trader),
    })


@bp.get('/api/shops/<username>/reviews')
def shop_reviews(username):
    limit = int_arg('limit', 10, 1, 50)
    with db() as con:
        trader = _trader(con, username)
        if not trader:
            return jsonify(error='This shop was not found.'), 404
        rows = con.execute(
            """SELECT r.id, r.stars, r.comment, r.created_at, r.reply, r.replied_at, b.first_name, oi.product_name
               FROM trader_ratings r JOIN users b ON b.id = r.buyer_id JOIN order_items oi ON oi.id = r.order_item_id
               WHERE r.trader_id=%s ORDER BY r.id DESC LIMIT %s""", (trader['id'], limit)).fetchall()
    return jsonify(reviews=[{'id': r['id'], 'reply': r['reply'], 'replied_at': iso(r['replied_at']), 'stars': r['stars'], 'comment': r['comment'], 'product_name': r['product_name'],
                             'buyer': r['first_name'], 'created_at': iso(r['created_at'])} for r in rows])


# ----------------------------------------------------------------------------- follow / unfollow
@bp.post('/api/shops/<username>/follow')
def follow_shop(username):
    me = current_user()
    if not me:
        return jsonify(error='Please log in to follow a shop.'), 401
    with db() as con:
        trader = _trader(con, username)
        if not trader:
            return jsonify(error='This shop was not found.'), 404
        if trader['id'] == me['id']:
            return jsonify(error="You can't follow your own shop."), 400
        added = con.execute('INSERT INTO follows(follower_id, trader_id) VALUES(%s,%s) ON CONFLICT DO NOTHING RETURNING 1',
                            (me['id'], trader['id'])).fetchone()
        if added:                                                   # only the first follow sends a notification
            who = me.get('store_name') or f"{me['first_name']} {me['last_name']}".strip()
            escrow_service.notify(con, trader['id'], 'New follower', f'{who} started following your shop.', 'trader-dashboard')
        followers = con.execute('SELECT COUNT(*)::int AS n FROM follows WHERE trader_id=%s', (trader['id'],)).fetchone()['n']
    return jsonify(following=True, followers=followers)


@bp.delete('/api/shops/<username>/follow')
def unfollow_shop(username):
    me = current_user()
    if not me:
        return jsonify(error='Please log in first.'), 401
    with db() as con:
        trader = _trader(con, username)
        if not trader:
            return jsonify(error='This shop was not found.'), 404
        con.execute('DELETE FROM follows WHERE follower_id=%s AND trader_id=%s', (me['id'], trader['id']))
        followers = con.execute('SELECT COUNT(*)::int AS n FROM follows WHERE trader_id=%s', (trader['id'],)).fetchone()['n']
    return jsonify(following=False, followers=followers)


# ----------------------------------------------------------------------------- rate a trader
@bp.post('/api/orders/items/<int:item_id>/rating')
@require_login
def rate_trader(item_id):
    data = json_body()
    try:
        stars = int(data.get('stars'))
    except (TypeError, ValueError):
        stars = 0
    comment = str(data.get('comment', '')).strip()
    if not 1 <= stars <= 5:
        return jsonify(error='Choose a rating from 1 to 5 stars.'), 400
    if len(comment) > 500:
        return jsonify(error='Please keep your comment under 500 characters.'), 400
    with db() as con:
        item = con.execute(
            """SELECT oi.id, oi.trader_id, oi.product_name, oi.escrow_status FROM order_items oi
               JOIN orders o ON o.id = oi.order_id WHERE oi.id=%s AND o.buyer_id=%s FOR UPDATE OF oi""",
            (item_id, g.user['id'])).fetchone()
        if not item or not item['trader_id']:
            return jsonify(error='Order item not found.'), 404
        if item['escrow_status'] != 'released':
            return jsonify(error='You can rate a trader after you confirm that you received the item.'), 409
        added = con.execute(
            'INSERT INTO trader_ratings(order_item_id, buyer_id, trader_id, stars, comment) VALUES(%s,%s,%s,%s,%s) '
            'ON CONFLICT (order_item_id) DO NOTHING RETURNING id', (item_id, g.user['id'], item['trader_id'], stars, comment)).fetchone()
        if not added:
            return jsonify(error='You have already rated this item.'), 409
        escrow_service.notify(con, item['trader_id'], f'New {stars}-star rating',
                              f"A buyer rated you for {item['product_name']}.", 'trader-dashboard')
    return jsonify(message='Thank you! Your rating was sent.', stars=stars)


@bp.post('/api/trader/reviews/<int:rating_id>/reply')
@require_role('trader')
def reply_to_review(rating_id):
    """The shop answers a review once (it can be edited later). Buyers see the answer under the review."""
    reply = str(json_body().get('reply', '')).strip()
    if not 2 <= len(reply) <= 400:
        return jsonify(error='Write a reply of 2 to 400 characters.'), 400
    with db() as con:
        row = con.execute('UPDATE trader_ratings SET reply=%s, replied_at=NOW() WHERE id=%s AND trader_id=%s RETURNING buyer_id, order_item_id',
                          (reply, rating_id, g.user['id'])).fetchone()
        if not row:
            return jsonify(error='Review not found.'), 404
        escrow_service.notify(con, row['buyer_id'], 'The shop replied to your review', reply[:120], 'orders')
    return jsonify(message='Reply posted.')


# ----------------------------------------------------------------------------- the trader's own counts
@bp.get('/api/trader/summary')
@require_role('trader')
def trader_summary():
    """Everything the trader's dashboard tiles need in one call."""
    uid = g.user['id']
    with db() as con:
        stats = _stats(con, uid)
        counts = con.execute(
            """SELECT
                 (SELECT COUNT(*) FROM products WHERE trader_id=%(u)s AND deleted_at IS NULL AND purged_at IS NULL)::int AS products,
                 (SELECT COUNT(*) FROM follows WHERE follower_id=%(u)s)::int AS following,
                 (SELECT COUNT(*) FROM notifications WHERE user_id=%(u)s AND read_at IS NULL)::int AS unread,
                 (SELECT COUNT(*) FROM order_items oi JOIN orders o ON o.id = oi.order_id
                    WHERE oi.trader_id=%(u)s AND o.status='Paid' AND oi.fulfilment_status <> 'Delivered')::int AS to_fulfil,
                 (SELECT COUNT(*) FROM order_items oi JOIN orders o ON o.id = oi.order_id
                    WHERE oi.trader_id=%(u)s AND o.status='Paid' AND oi.fulfilment_status = 'Delivered')::int AS fulfilled""",
            {'u': uid}).fetchone()
        verified = con.execute('SELECT is_verified FROM users WHERE id=%s', (uid,)).fetchone()['is_verified']
    return jsonify(products=counts['products'], followers=stats['followers'], likes=stats['likes'], following=counts['following'],
                   unread=counts['unread'], to_fulfil=counts['to_fulfil'], fulfilled=counts['fulfilled'],
                   rating=float(stats['rating']) if stats['rating'] is not None else None,
                   rating_count=stats['rating_count'], is_verified=bool(verified))


# ----------------------------------------------------------------------------- ratings of one product, with replies from anyone signed in
def _reply_name(r):
    return (r['store_name'] if r['role'] == 'trader' and r['store_name'] else f"{r['first_name']}".strip()) or 'Shopper'


@bp.get('/api/products/<int:product_id>/ratings')
def product_ratings(product_id):
    """The latest ratings of a product (3 by default). Each comes with its replies: the shop's and other shoppers'."""
    limit, offset = int_arg('limit', 3, 1, 30), int_arg('offset', 0, 0, 1000)
    with db() as con:
        prod = con.execute('SELECT p.id, p.trader_id FROM products p JOIN users u ON u.id = p.trader_id WHERE p.id=%s AND p.is_active AND ' + countries.visible_sql(countries.viewer_country(current_user())), (product_id,)).fetchone()
        if not prod:
            return jsonify(error='This product was not found.'), 404
        base = con.execute("""SELECT ROUND(AVG(r.stars)::numeric, 1) AS rating, COUNT(*)::int AS n FROM trader_ratings r JOIN order_items oi ON oi.id = r.order_item_id
                              WHERE oi.product_id=%s""", (product_id,)).fetchone()
        rows = con.execute("""SELECT r.id, r.stars, r.comment, r.created_at, r.reply, r.replied_at, b.first_name
                              FROM trader_ratings r JOIN users b ON b.id = r.buyer_id JOIN order_items oi ON oi.id = r.order_item_id
                              WHERE oi.product_id=%s ORDER BY r.id DESC LIMIT %s OFFSET %s""", (product_id, limit + 1, offset)).fetchall()
        page = rows[:limit]
        replies = {}
        if page:
            for x in con.execute("""SELECT p.id, p.rating_id, p.user_id, p.body, p.created_at, u.first_name, u.store_name, u.role
                                    FROM rating_replies p JOIN users u ON u.id = p.user_id WHERE p.rating_id = ANY(%s) ORDER BY p.id""", ([r['id'] for r in page],)).fetchall():
                replies.setdefault(x['rating_id'], []).append({'id': x['id'], 'name': _reply_name(x), 'text': x['body'], 'created_at': iso(x['created_at']),
                                                               'is_owner': x['user_id'] == prod['trader_id'], 'mine': bool(current_user() and current_user()['id'] == x['user_id'])})
        out = []
        for r in page:
            thread = []
            if r['reply']:                                     # the shop's original one-time reply comes first
                thread.append({'id': None, 'name': 'Shop owner', 'text': r['reply'], 'created_at': iso(r['replied_at']), 'is_owner': True, 'mine': False})
            out.append({'id': r['id'], 'stars': r['stars'], 'comment': r['comment'], 'buyer': r['first_name'], 'created_at': iso(r['created_at']),
                        'replies': thread + replies.get(r['id'], [])})
    return jsonify(rating=float(base['rating']) if base['rating'] is not None else None, count=base['n'], ratings=out, has_more=len(rows) > limit)


@bp.post('/api/ratings/<int:rating_id>/replies')
def add_rating_reply(rating_id):
    """Any signed-in shopper or trader can reply to a public rating, like the shop owner does."""
    me = current_user()
    if not me:
        return jsonify(error='Please log in to reply.'), 401
    if too_many_requests('rating_reply', 20, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    text = re.sub(r'\s+', ' ', re.sub(r'[<>]', '', str(json_body().get('text', '')))).strip()
    if not 2 <= len(text) <= 300:
        return jsonify(error='Write a reply of 2 to 300 characters.'), 400
    with db() as con:
        row = con.execute("""SELECT r.id, r.buyer_id, oi.product_id FROM trader_ratings r JOIN order_items oi ON oi.id = r.order_item_id
                             JOIN products p ON p.id = oi.product_id JOIN users u ON u.id = p.trader_id
                             WHERE r.id=%s AND p.is_active AND """ + countries.visible_sql(countries.viewer_country(me)), (rating_id,)).fetchone()
        if not row:
            return jsonify(error='This rating was not found.'), 404
        reply = con.execute('INSERT INTO rating_replies (rating_id, user_id, body) VALUES (%s,%s,%s) RETURNING id', (rating_id, me['id'], text)).fetchone()
        if row['buyer_id'] != me['id']:
            escrow_service.notify(con, row['buyer_id'], 'New reply to your rating', text[:120], 'orders')
    return jsonify(ok=True, id=reply['id'])


@bp.delete('/api/ratings/replies/<int:reply_id>')
def delete_rating_reply(reply_id):
    me = current_user()
    if not me:
        return jsonify(error='Please log in.'), 401
    with db() as con:
        gone = con.execute('DELETE FROM rating_replies WHERE id=%s AND user_id=%s RETURNING id', (reply_id, me['id'])).fetchone()
    return (jsonify(ok=True) if gone else (jsonify(error='Reply not found.'), 404))
