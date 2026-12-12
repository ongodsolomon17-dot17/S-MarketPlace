"""Trader social links, and aggregated search-visibility analytics for traders.

Analytics are counters per shop / product / day only: no search words, no user ids, no locations are ever stored.
"""
from datetime import date, timedelta

from flask import Blueprint, g, jsonify, request

from auth import current_user, require_role
from database import db
from helpers import TOO_MANY_MESSAGE, int_arg, json_body, too_many_requests
from links import clean_link_list, domain_of

bp = Blueprint('discovery', __name__)


# ----------------------------------------------------------------------------- links
def links_for(con, trader_id):
    rows = con.execute('SELECT kind, url FROM trader_links WHERE trader_id=%s ORDER BY position, id', (trader_id,)).fetchall()
    return [{'kind': r['kind'], 'url': r['url'], 'domain': domain_of(r['url'])} for r in rows]


@bp.get('/api/trader/links')
@require_role('trader')
def get_links():
    with db() as con:
        return jsonify(links=links_for(con, g.user['id']))


@bp.put('/api/trader/links')
@require_role('trader')
def put_links():
    """Replace the whole list (add, edit and remove are all one save)."""
    if too_many_requests('trader-links', 30, 600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    clean, error = clean_link_list(json_body().get('links'))
    if error:
        return jsonify(error=error), 400
    with db() as con:
        con.execute('DELETE FROM trader_links WHERE trader_id=%s', (g.user['id'],))
        for position, item in enumerate(clean):
            con.execute('INSERT INTO trader_links(trader_id, kind, url, position) VALUES(%s,%s,%s,%s)', (g.user['id'], item['kind'], item['url'], position))
        links = links_for(con, g.user['id'])
    return jsonify(message='Links saved.' if links else 'All links removed.', links=links)


# ----------------------------------------------------------------------------- recording (never raises into the caller)
def _bump_traders(con, rows):
    """rows: {trader_id: {column: amount}}"""
    columns = ('shop_impressions', 'product_impressions', 'product_clicks', 'shop_visits', 'via_hashtag', 'via_geo')
    for trader_id, counts in rows.items():
        values = [counts.get(c, 0) for c in columns]
        con.execute(f"""INSERT INTO discovery_daily(trader_id, day, {', '.join(columns)}) VALUES(%s, CURRENT_DATE, {', '.join(['%s'] * len(columns))})
                        ON CONFLICT (trader_id, day) DO UPDATE SET {', '.join(f'{c} = discovery_daily.{c} + EXCLUDED.{c}' for c in columns)}""",
                    (trader_id, *values))


def record_search(con, shop_hits, product_hits):
    """shop_hits / product_hits: lists of (trader_id[, product_id], via_hashtag, via_geo). Best effort."""
    try:
        with con.transaction():
            rows, products = {}, {}
            for trader_id, via_tag, via_geo in shop_hits:
                r = rows.setdefault(trader_id, {})
                r['shop_impressions'] = r.get('shop_impressions', 0) + 1
                r['via_hashtag'] = r.get('via_hashtag', 0) + (1 if via_tag else 0)
                r['via_geo'] = r.get('via_geo', 0) + (1 if via_geo else 0)
            for trader_id, product_id, via_tag, via_geo in product_hits:
                r = rows.setdefault(trader_id, {})
                r['product_impressions'] = r.get('product_impressions', 0) + 1
                r['via_hashtag'] = r.get('via_hashtag', 0) + (1 if via_tag else 0)
                r['via_geo'] = r.get('via_geo', 0) + (1 if via_geo else 0)
                products[product_id] = products.get(product_id, 0) + 1
            _bump_traders(con, rows)
            for product_id, n in products.items():
                con.execute("""INSERT INTO discovery_products(product_id, day, impressions) VALUES(%s, CURRENT_DATE, %s)
                               ON CONFLICT (product_id, day) DO UPDATE SET impressions = discovery_products.impressions + EXCLUDED.impressions""", (product_id, n))
    except Exception:       # analytics must never break a search
        pass


def record_visit(con, trader_id):
    try:
        with con.transaction():
            _bump_traders(con, {trader_id: {'shop_visits': 1}})
    except Exception:
        pass


@bp.post('/api/discovery/click')
def search_click():
    """A shopper opened a product from search results."""
    if too_many_requests('discovery-click', 120, 600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    try:
        product_id = int(json_body().get('product_id'))
    except (TypeError, ValueError):
        return jsonify(error='Invalid product.'), 400
    me = current_user()
    with db() as con:
        product = con.execute('SELECT trader_id FROM products WHERE id=%s AND is_active', (product_id,)).fetchone()
        if product and not (me and me['id'] == product['trader_id']):
            try:
                with con.transaction():
                    _bump_traders(con, {product['trader_id']: {'product_clicks': 1}})
                    con.execute("""INSERT INTO discovery_products(product_id, day, clicks) VALUES(%s, CURRENT_DATE, 1)
                                   ON CONFLICT (product_id, day) DO UPDATE SET clicks = discovery_products.clicks + 1""", (product_id,))
            except Exception:
                pass
    return jsonify(ok=True)


# ----------------------------------------------------------------------------- the trader's own numbers
@bp.get('/api/trader/search-analytics')
@require_role('trader')
def search_analytics():
    days = int_arg('days', 30, 1, 90)
    since = date.today() - timedelta(days=days - 1)
    with db() as con:
        series = con.execute("""SELECT day, shop_impressions, product_impressions, product_clicks, shop_visits, via_hashtag, via_geo
                                FROM discovery_daily WHERE trader_id=%s AND day >= %s ORDER BY day""", (g.user['id'], since)).fetchall()
        top = con.execute("""SELECT p.id, p.name, p.image, SUM(d.impressions)::int AS impressions, SUM(d.clicks)::int AS clicks
                             FROM discovery_products d JOIN products p ON p.id = d.product_id
                             WHERE p.trader_id=%s AND d.day >= %s GROUP BY p.id ORDER BY impressions DESC, clicks DESC LIMIT 5""", (g.user['id'], since)).fetchall()
    keys = ('shop_impressions', 'product_impressions', 'product_clicks', 'shop_visits', 'via_hashtag', 'via_geo')
    totals = {k: sum(r[k] for r in series) for k in keys}
    return jsonify(days=days, totals=totals,
                   series=[{'day': r['day'].isoformat(), **{k: r[k] for k in keys}} for r in series],
                   top_products=[dict(r) for r in top])
