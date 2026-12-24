"""Likes, shares and the activity center.

* Anyone signed in can like another trader's product (once) and unlike it again.
* Sharing a product (copying its link, the phone's share sheet, or sending it in a chat) is recorded.
* The activity center is a personal timeline built from what is already stored (orders, ratings,
  follows, likes ...), so it also shows what happened before this screen existed. Each person only
  ever sees their own activity; traders also see what happened in their shop.
"""
from flask import Blueprint, g, jsonify, request

from auth import current_user, require_login
from database import db
from helpers import TOO_MANY_MESSAGE, int_arg, iso, json_body, public_product_dict, too_many_requests
from routes.shop import PRODUCT_SELECT

bp = Blueprint('social', __name__)


def _like_count(con, product_id):
    return con.execute('SELECT COUNT(*)::int AS n FROM product_likes WHERE product_id=%s', (product_id,)).fetchone()['n']


# ----------------------------------------------------------------------------- likes
@bp.post('/api/products/<int:product_id>/like')
@require_login
def like_product(product_id):
    if too_many_requests('like', 120, 60):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    with db() as con:
        product = con.execute('SELECT trader_id FROM products WHERE id=%s AND is_active', (product_id,)).fetchone()
        if not product:
            return jsonify(error='This product is no longer available.'), 404
        if product['trader_id'] == g.user['id']:
            return jsonify(error="You can't like your own product."), 400
        con.execute('INSERT INTO product_likes(user_id, product_id) VALUES(%s,%s) ON CONFLICT DO NOTHING', (g.user['id'], product_id))
        count = _like_count(con, product_id)
    return jsonify(liked=True, like_count=count)


@bp.delete('/api/products/<int:product_id>/like')
@require_login
def unlike_product(product_id):
    if too_many_requests('like', 120, 60):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    with db() as con:
        con.execute('DELETE FROM product_likes WHERE user_id=%s AND product_id=%s', (g.user['id'], product_id))
        count = _like_count(con, product_id)
    return jsonify(liked=False, like_count=count)


@bp.get('/api/likes/products')
@require_login
def liked_products():
    """The products I liked that are still on sale, newest like first."""
    limit, offset = int_arg('limit', 40, 1, 100), int_arg('offset', 0, 0, 100000)
    with db() as con:
        rows = con.execute(PRODUCT_SELECT.replace(' WHERE p.is_active',
                           ' JOIN product_likes mine ON mine.product_id = p.id AND mine.user_id = %s WHERE p.is_active')
                           + ' AND p.stock > 0 ORDER BY mine.created_at DESC LIMIT %s OFFSET %s', (g.user['id'], limit, offset)).fetchall()
    return jsonify(products=[public_product_dict(row) for row in rows], has_more=len(rows) == limit)


# ----------------------------------------------------------------------------- saved for later (private)
SAVED_LIMIT = 200


@bp.post('/api/products/<int:product_id>/save')
@require_login
def save_product(product_id):
    """Keep a product in my private "Saved" list. Nobody else (not even the trader) can see it."""
    if too_many_requests('save', 120, 60):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    with db() as con:
        product = con.execute('SELECT trader_id FROM products WHERE id=%s AND is_active', (product_id,)).fetchone()
        if not product:
            return jsonify(error='This product is no longer available.'), 404
        if product['trader_id'] == g.user['id']:
            return jsonify(error="You can't save your own product."), 400
        have = con.execute('SELECT COUNT(*)::int AS n FROM saved_items WHERE user_id=%s', (g.user['id'],)).fetchone()['n']
        exists = con.execute('SELECT 1 FROM saved_items WHERE user_id=%s AND product_id=%s', (g.user['id'], product_id)).fetchone()
        if have >= SAVED_LIMIT and not exists:
            return jsonify(error=f'You can save up to {SAVED_LIMIT} products. Remove some first.'), 400
        con.execute('INSERT INTO saved_items(user_id, product_id) VALUES(%s,%s) ON CONFLICT DO NOTHING', (g.user['id'], product_id))
    return jsonify(saved=True)


@bp.delete('/api/products/<int:product_id>/save')
@require_login
def unsave_product(product_id):
    if too_many_requests('save', 120, 60):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    with db() as con:
        con.execute('DELETE FROM saved_items WHERE user_id=%s AND product_id=%s', (g.user['id'], product_id))
    return jsonify(saved=False)


@bp.get('/api/saved/products')
@require_login
def saved_products():
    """My saved products that are still listed, newest first (sold-out ones stay so I can see when they return)."""
    limit, offset = int_arg('limit', 40, 1, 100), int_arg('offset', 0, 0, 100000)
    with db() as con:
        rows = con.execute(PRODUCT_SELECT.replace(' WHERE p.is_active',
                           ' JOIN saved_items mine ON mine.product_id = p.id AND mine.user_id = %s WHERE p.is_active')
                           + ' ORDER BY mine.created_at DESC LIMIT %s OFFSET %s', (g.user['id'], limit, offset)).fetchall()
    return jsonify(products=[public_product_dict(row) for row in rows], has_more=len(rows) == limit)


@bp.get('/api/saved/mine')
@require_login
def my_saved_ids():
    with db() as con:
        rows = con.execute('SELECT product_id FROM saved_items WHERE user_id=%s ORDER BY created_at DESC LIMIT 500', (g.user['id'],)).fetchall()
    return jsonify(product_ids=[row['product_id'] for row in rows])


@bp.get('/api/following')
@require_login
def followed_shops():
    with db() as con:
        rows = con.execute("""SELECT u.username, u.first_name, u.last_name, u.store_name, u.profile_image, u.is_verified,
                  (SELECT COUNT(*)::int FROM products p WHERE p.trader_id=u.id AND p.is_active AND p.stock > 0) AS product_count
           FROM follows f JOIN users u ON u.id = f.trader_id WHERE f.follower_id=%s ORDER BY f.created_at DESC LIMIT 200""",
                           (g.user['id'],)).fetchall()
    return jsonify(shops=[dict(row) for row in rows])


@bp.get('/api/account/summary')
@require_login
def account_summary():
    """The numbers on the account screen."""
    me = g.user['id']
    with db() as con:
        row = con.execute("""SELECT
            (SELECT COUNT(*)::int FROM orders o WHERE o.buyer_id=%(me)s AND o.status='Paid'
                 AND EXISTS (SELECT 1 FROM order_items i WHERE i.order_id=o.id AND i.fulfilment_status <> 'Delivered' AND i.escrow_status <> 'refunded')) AS on_the_way,
            (SELECT COUNT(*)::int FROM order_items i JOIN orders o ON o.id=i.order_id WHERE o.buyer_id=%(me)s AND i.fulfilment_status='Delivered') AS delivered,
            (SELECT COUNT(*)::int FROM product_likes l JOIN products p ON p.id=l.product_id AND p.is_active AND p.stock > 0 WHERE l.user_id=%(me)s) AS liked,
            (SELECT COUNT(*)::int FROM saved_items sv JOIN products p ON p.id=sv.product_id AND p.is_active WHERE sv.user_id=%(me)s) AS saved,
            (SELECT COUNT(*)::int FROM follows WHERE follower_id=%(me)s) AS following,
            (SELECT COUNT(*)::int FROM notifications WHERE user_id=%(me)s AND read_at IS NULL) AS unread""", {'me': me}).fetchone()
    return jsonify(dict(row))


@bp.get('/api/likes/mine')
@require_login
def my_likes():
    """The ids of the products I liked, so the hearts can be filled in."""
    with db() as con:
        rows = con.execute('SELECT product_id FROM product_likes WHERE user_id=%s ORDER BY created_at DESC LIMIT 2000',
                           (g.user['id'],)).fetchall()
    return jsonify(product_ids=[row['product_id'] for row in rows])


# ----------------------------------------------------------------------------- shares
def record_share(con, user_id, product_id, channel):
    """Remember a share. Repeating it within a minute counts once."""
    con.execute("""INSERT INTO product_shares(user_id, product_id, channel)
                   SELECT %(u)s::bigint, %(p)s::bigint, %(c)s::text WHERE NOT EXISTS (
                       SELECT 1 FROM product_shares WHERE user_id=%(u)s::bigint AND product_id=%(p)s::bigint AND channel=%(c)s::text
                          AND created_at > NOW() - INTERVAL '1 minute')""",
                {'u': user_id, 'p': product_id, 'c': channel})


@bp.post('/api/products/<int:product_id>/share')
def share_product(product_id):
    """Note that someone shared a product link. Guests may share too; only members get it in their activity."""
    if too_many_requests('share', 60, 60):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    json_body()
    user = current_user()
    with db() as con:
        if not con.execute('SELECT 1 FROM products WHERE id=%s AND is_active', (product_id,)).fetchone():
            return jsonify(error='This product is no longer available.'), 404
        if user:
            record_share(con, user['id'], product_id, 'link')
    return jsonify(ok=True)


# ----------------------------------------------------------------------------- activity center
# Every part returns the same columns: kind, at, subject, detail, amount, product_id.
_SHOPPING = """
  SELECT 'order' AS kind, o.created_at AS at,
         'Order #' || o.id AS subject, o.status || ' · ' || COALESCE(
            (SELECT string_agg(product_name || ' × ' || quantity, ', ' ORDER BY id) FROM order_items WHERE order_id=o.id), '') AS detail,
         o.total AS amount, NULL::bigint AS product_id
    FROM orders o WHERE o.buyer_id=%(me)s
  UNION ALL
  SELECT 'received', oi.released_at, oi.product_name, 'You confirmed delivery (order #' || oi.order_id || ')', NULL, oi.product_id
    FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE o.buyer_id=%(me)s AND oi.released_at IS NOT NULL
  UNION ALL
  SELECT 'dispute', d.created_at, oi.product_name, 'You reported a problem · ' || d.status, NULL, oi.product_id
    FROM disputes d JOIN order_items oi ON oi.id=d.order_item_id WHERE d.buyer_id=%(me)s
  UNION ALL
  SELECT 'rating_given', r.created_at, oi.product_name, 'You gave ' || r.stars || ' star(s)', NULL, oi.product_id
    FROM trader_ratings r JOIN order_items oi ON oi.id=r.order_item_id WHERE r.buyer_id=%(me)s
  UNION ALL
  SELECT 'like', l.created_at, p.name, 'You liked this product', NULL, p.id
    FROM product_likes l JOIN products p ON p.id=l.product_id WHERE l.user_id=%(me)s
  UNION ALL
  SELECT 'share', s.created_at, p.name, CASE s.channel WHEN 'chat' THEN 'You shared it in a chat' ELSE 'You shared its link' END, NULL, p.id
    FROM product_shares s JOIN products p ON p.id=s.product_id WHERE s.user_id=%(me)s
  UNION ALL
  SELECT 'follow', f.created_at, COALESCE(NULLIF(u.store_name, ''), u.username), 'You followed this shop', NULL, NULL
    FROM follows f JOIN users u ON u.id=f.trader_id WHERE f.follower_id=%(me)s
"""
_SELLING = """
  SELECT 'product_added' AS kind, p.created_at AS at, p.name AS subject, 'You added this product' AS detail, p.price AS amount, p.id AS product_id
    FROM products p WHERE p.trader_id=%(me)s AND p.deleted_at IS NULL
  UNION ALL
  SELECT 'product_deleted', p.deleted_at, p.name, 'You deleted this product', NULL, NULL
    FROM products p WHERE p.trader_id=%(me)s AND p.deleted_at IS NOT NULL
  UNION ALL
  SELECT 'deal', d.created_at, d.title, 'You posted a Fast Finger deal', d.price, NULL
    FROM flash_deals d WHERE d.trader_id=%(me)s
  UNION ALL
  SELECT 'sale', o.paid_at, oi.product_name || ' × ' || oi.quantity, 'Sold (order #' || o.id || ')', oi.unit_price * oi.quantity, oi.product_id
    FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE oi.trader_id=%(me)s AND o.status='Paid'
  UNION ALL
  SELECT 'like_received', l.created_at, p.name, u.first_name || ' liked your product', NULL, p.id
    FROM product_likes l JOIN products p ON p.id=l.product_id JOIN users u ON u.id=l.user_id WHERE p.trader_id=%(me)s
  UNION ALL
  SELECT 'share_received', s.created_at, p.name, u.first_name || ' shared your product', NULL, p.id
    FROM product_shares s JOIN products p ON p.id=s.product_id JOIN users u ON u.id=s.user_id
    WHERE p.trader_id=%(me)s AND s.user_id<>%(me)s
  UNION ALL
  SELECT 'follower', f.created_at, u.first_name, 'Started following your shop', NULL, NULL
    FROM follows f JOIN users u ON u.id=f.follower_id WHERE f.trader_id=%(me)s
  UNION ALL
  SELECT 'rating_received', r.created_at, oi.product_name, r.stars || ' star rating from a buyer', NULL, oi.product_id
    FROM trader_ratings r JOIN order_items oi ON oi.id=r.order_item_id WHERE r.trader_id=%(me)s
  UNION ALL
  SELECT 'payout', w.created_at, 'Payout request', 'Status: ' || w.status, w.amount, NULL
    FROM payouts w WHERE w.trader_id=%(me)s
"""


@bp.get('/api/activity')
@require_login
def my_activity():
    """My latest activity, newest first. `group` = all | shopping | shop (the last one is for traders)."""
    trader = g.user['role'] == 'trader'
    parts = {'shopping': _SHOPPING}
    if trader:
        parts['shop'] = _SELLING
    limit, offset = int_arg('limit', 30, 1, 100), int_arg('offset', 0, 0, 5000)
    group = request.args.get('group', 'all')
    chosen = [parts[group]] if group in parts else list(parts.values())
    sql = ('SELECT * FROM (' + ' UNION ALL '.join(chosen) + ') activity WHERE at IS NOT NULL '
           'ORDER BY at DESC, kind, subject LIMIT %(limit)s OFFSET %(offset)s')
    with db() as con:
        rows = con.execute(sql, {'me': g.user['id'], 'limit': limit + 1, 'offset': offset}).fetchall()
    items = [{**dict(row), 'at': iso(row['at']), 'amount': float(row['amount']) if row['amount'] is not None else None}
             for row in rows[:limit]]
    return jsonify(items=items, has_more=len(rows) > limit, is_trader=trader)
