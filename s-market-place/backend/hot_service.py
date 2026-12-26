"""The "Hot" tab: products people are suddenly paying attention to, shown nearest-first (the shopper's city, then state, then country).

HOW IT WORKS (in plain words)
1. Signals from the last 7 days: people who looked at a product, added it to the cart, bought it, or liked it.
   Each PERSON counts once per kind of action on a product (ten refreshes by one person are one view), and a trader's
   own activity on their own products is ignored, so nobody can pump their own listing.
2. Stronger actions count more (view 1, like 3, cart 4, purchase 8) and newer actions count more: the weight halves every 2 days,
   so "hot" means hot NOW, not hot last month.
3. A product needs a score of at least MIN_HOT to be called hot (so one stray view never makes a product hot).
4. Where the shop is decides the order, as the shopper asked: shops in the shopper's CITY first, then the rest of their STATE,
   then the rest of their COUNTRY (only shops this shopper may see). Inside each step the hottest comes first.
   A guest, or someone with no saved address, simply sees their country's hottest.
5. The score table is rebuilt at most every few minutes and shared by everyone (one aggregate query, not one per visit).
"""
import re
import threading
import time

import countries
from database import db

WINDOW_DAYS = 7
HALF_LIFE_DAYS = 2
WEIGHTS = {'view': 1.0, 'like': 3.0, 'cart': 4.0, 'purchase': 8.0}
MIN_HOT = 2.0
BADGE_TOP = 24            # the 🔥 badge goes on the hottest products overall
CACHE_SECONDS = 300
MAX_LIST = 200

_lock = threading.Lock()
_cache = {'at': 0.0, 'rows': []}


def norm(text):
    return re.sub(r'\s+', ' ', re.sub(r'\bstate\b|\bcity\b', '', str(text or '').lower())).strip()


def _rebuild(con):
    rows = con.execute("""
        WITH ev AS (
            SELECT product_id, kind, COALESCE(user_id::text, 'v:' || visitor_id) AS actor, MAX(created_at) AS at
              FROM interactions
             WHERE product_id IS NOT NULL AND kind IN ('view', 'cart', 'purchase')
               AND created_at > NOW() - make_interval(days => %(w)s) AND (user_id IS NOT NULL OR visitor_id <> '')
             GROUP BY product_id, kind, COALESCE(user_id::text, 'v:' || visitor_id)
            UNION ALL
            SELECT product_id, 'like', user_id::text, created_at FROM product_likes
             WHERE created_at > NOW() - make_interval(days => %(w)s)),
        scored AS (
            SELECT ev.product_id,
                   SUM((CASE ev.kind WHEN 'view' THEN %(view)s WHEN 'like' THEN %(like)s WHEN 'cart' THEN %(cart)s ELSE %(purchase)s END)
                       * POWER(0.5, EXTRACT(EPOCH FROM NOW() - ev.at) / 86400.0 / %(half)s)) AS score
              FROM ev JOIN products p ON p.id = ev.product_id
             WHERE p.is_active AND p.stock > 0 AND ev.actor <> p.trader_id::text
             GROUP BY ev.product_id)
        SELECT s.product_id AS id, s.score, u.country, LOWER(COALESCE(a.city, '')) AS city, LOWER(COALESCE(a.state, '')) AS state
          FROM scored s JOIN products p ON p.id = s.product_id JOIN users u ON u.id = p.trader_id
          LEFT JOIN trader_pickup_addresses a ON a.trader_id = p.trader_id
         WHERE s.score >= %(min)s ORDER BY s.score DESC LIMIT %(cap)s""",
                       {'w': WINDOW_DAYS, 'half': HALF_LIFE_DAYS, 'min': MIN_HOT, 'cap': 600, **WEIGHTS}).fetchall()
    return [{'id': r['id'], 'score': float(r['score']), 'country': r['country'], 'city': norm(r['city']), 'state': norm(r['state'])} for r in rows]


def hot_rows(con=None, force=False):
    """Every hot product with its score and shop place, best first (shared, rebuilt every few minutes)."""
    now = time.monotonic()
    if not force and now - _cache['at'] < CACHE_SECONDS and _cache['at']:
        return _cache['rows']
    with _lock:
        if not force and time.monotonic() - _cache['at'] < CACHE_SECONDS and _cache['at']:
            return _cache['rows']
        if con is None:
            with db() as own:
                rows = _rebuild(own)
        else:
            rows = _rebuild(con)
        _cache.update(at=time.monotonic(), rows=rows)
        return rows


def hot_ids():
    """The ids that get the 🔥 badge. Never breaks a product list: any trouble means "no badges"."""
    try:
        return {r['id'] for r in hot_rows()[:BADGE_TOP]}
    except Exception:    # noqa: BLE001
        return set()


def reset_cache():
    _cache.update(at=0.0, rows=[])


def ranked(rows, country, city, state):
    """[(id, scope, score)] - the shopper's city first, then their state, then the rest; each hottest first."""
    city, state = norm(city), norm(state)
    out = []
    for r in rows:
        if city and r['city'] and r['city'] == city and (not state or not r['state'] or r['state'] == state):
            tier, scope = 0, 'city'
        elif state and r['state'] and r['state'] == state:
            tier, scope = 1, 'state'
        else:
            tier, scope = 2, 'country'
        out.append((tier, -r['score'], r['id'], scope))
    out.sort()
    return [(i, scope, -neg) for _, neg, i, scope in out]


def viewer_place(con, user):
    """(city, state) from the shopper's saved address, else ('', '') - only the country is known."""
    if not user:
        return '', ''
    row = con.execute('SELECT city, state FROM saved_addresses WHERE user_id=%s ORDER BY is_default DESC, id DESC LIMIT 1', (user['id'],)).fetchone()
    return (row['city'] or '', row['state'] or '') if row else ('', '')
