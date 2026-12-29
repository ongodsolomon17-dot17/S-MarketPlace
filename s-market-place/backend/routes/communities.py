"""Communities: find traders by place and shop type.

* Shop-type community: one per state and shop category ("Perfumes in Rivers State"). Every state has every type.
* Area community: opens by itself when 20 REAL shops (verified, active, with a product) of one category share one area. The
  system names it from the area and the category ("Garrison Perfume Community").
* A trader can join 2 communities; more needs an admin's approval.
* Privacy: shoppers only ever see the AREA of a shop. The address and map pin a trader gives are stored for the trader only.
* No group chat. Communities are for discovery: lists of shops, local products and what is hot there.
"""
import difflib
import re
import time

from flask import Blueprint, g, jsonify, request

import countries
import hot_service
from auth import current_user, require_login, require_perm, require_role
from categories import list_categories
from database import db
from helpers import TOO_MANY_MESSAGE, int_arg, iso, json_body, public_product_dict, too_many_requests
from routes.shop import PRODUCT_SELECT


bp = Blueprint('communities', __name__)
TARGET = 20                       # default: verified shops in one area and category before the area community opens (admin can change it)
DEFAULT_UNVERIFIED = 0
BASE_JOINS = 2
# a member counts only if the shop is real: verified, not suspended, with at least one live product
REAL = ("u.role='trader' AND u.country = m.country "
        "AND (u.suspended_at IS NULL OR (u.suspended_until IS NOT NULL AND u.suspended_until < NOW())) "
        "AND EXISTS (SELECT 1 FROM products p WHERE p.trader_id = u.id AND p.is_active)")
FROM_REAL = f"FROM community_members m JOIN users u ON u.id = m.trader_id WHERE {REAL}"


def norm(text):
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9 ]', ' ', str(text or '').lower())).strip()


def clean(text, size):
    return re.sub(r'\s+', ' ', re.sub(r'[<>]', '', str(text or ''))).strip()[:size]


def area_key(country, state, city, area, category):
    return '|'.join([country, norm(state), norm(city), norm(area), norm(category)])


def slugify(text):
    return re.sub(r'-+', '-', re.sub(r'[^a-z0-9]+', '-', str(text).lower())).strip('-')[:150]


def short_type(category):
    """'Perfumes & Fragrances' -> 'Perfume', 'Fashion & Apparel' -> 'Fashion', 'Electronics' -> 'Electronics'."""
    word = re.split(r'\s*(?:&|and|,|/)\s*', str(category), maxsplit=1)[0].strip() or str(category)
    return word[:-1] if word.lower().endswith('s') and not word.lower().endswith(('ss', 'ics')) else word


def community_name(area, category):
    return f'{area} {short_type(category)} Community'


def thresholds(con):
    """(verified shops needed, not-yet-verified shops needed) before an area community opens. Set by an admin."""
    r = con.execute('SELECT min_verified, min_unverified FROM community_settings WHERE id=1').fetchone()
    return (r['min_verified'], r['min_unverified']) if r else (TARGET, DEFAULT_UNVERIFIED)


_last_formed = [0.0]


def form_areas(con, force=False):
    """Open every area community that has enough verified AND enough not-yet-verified real shops. Once opened it stays (so its link never breaks).
    It scans every member, so reading pages only runs it once a minute; joining, leaving and saving the settings run it at once (force)."""
    now = time.monotonic()
    if not force and now - _last_formed[0] < 60:
        return
    _last_formed[0] = now
    mv, mu = thresholds(con)
    rows = con.execute(f"""SELECT m.country, MIN(m.state) AS state, MIN(m.city) AS city, MIN(m.area) AS area, MIN(m.category) AS category
                           {FROM_REAL}
                           GROUP BY m.country, lower(regexp_replace(m.state,'[^A-Za-z0-9]+',' ','g')),
                                    lower(regexp_replace(m.city,'[^A-Za-z0-9]+',' ','g')), lower(regexp_replace(m.area,'[^A-Za-z0-9]+',' ','g')),
                                    lower(regexp_replace(m.category,'[^A-Za-z0-9]+',' ','g'))
                           HAVING COUNT(DISTINCT m.trader_id) FILTER (WHERE u.is_verified) >= %s
                              AND COUNT(DISTINCT m.trader_id) FILTER (WHERE NOT u.is_verified) >= %s""", (mv, mu)).fetchall()
    for r in rows:
        key = area_key(r['country'], r['state'], r['city'], r['area'], r['category'])
        if con.execute('SELECT 1 FROM communities WHERE area_key=%s', (key,)).fetchone():
            continue
        name = community_name(r['area'], r['category'])
        slug = slugify(f"{r['area']}-{r['city']}-{r['category']}")
        con.execute("INSERT INTO communities (slug, country, state, city, area, category, name, area_key) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT DO NOTHING", (slug, r['country'], r['state'], r['city'], r['area'], r['category'], name, key))


def _member_match(alias='m'):
    """SQL that ties a member row to a community row `c`."""
    return (f"{alias}.country=c.country AND lower(regexp_replace({alias}.state,'[^A-Za-z0-9]+',' ','g'))=lower(regexp_replace(c.state,'[^A-Za-z0-9]+',' ','g')) "
            f"AND lower(regexp_replace({alias}.city,'[^A-Za-z0-9]+',' ','g'))=lower(regexp_replace(c.city,'[^A-Za-z0-9]+',' ','g')) "
            f"AND lower(regexp_replace({alias}.area,'[^A-Za-z0-9]+',' ','g'))=lower(regexp_replace(c.area,'[^A-Za-z0-9]+',' ','g')) "
            f"AND lower({alias}.category)=lower(c.category)")


def card(con, c):
    """(public summary, [trader ids]) of one area community: only real shops count."""
    members = con.execute(f"SELECT DISTINCT m.trader_id FROM communities c, community_members m JOIN users u ON u.id = m.trader_id "
                          f"WHERE c.id=%s AND {REAL} AND {_member_match('m')}", (c['id'],)).fetchall()
    ids = [r['trader_id'] for r in members]
    products = con.execute('SELECT COUNT(*)::int AS n FROM products WHERE is_active AND trader_id = ANY(%s)', (ids,)).fetchone()['n'] if ids else 0
    return {'slug': c['slug'], 'name': c['name'], 'city': c['city'], 'area': c['area'], 'state': c['state'], 'category': c['category'],
            'traders': len(ids), 'products': products}, ids


def _viewer(con):
    user = current_user()
    country = countries.viewer_country(user)
    city, state = hot_service.viewer_place(con, user)
    return user, country, city.strip(), state.strip()


def _states(con, country):
    rows = con.execute(f"SELECT MIN(m.state) AS state, COUNT(DISTINCT m.trader_id)::int AS n {FROM_REAL} AND m.country=%s "
                       "GROUP BY lower(regexp_replace(m.state,'[^A-Za-z0-9]+',' ','g')) ORDER BY n DESC, state", (country,)).fetchall()
    return [r['state'] for r in rows]


def _pick_state(want, states, home):
    for choice in (want, home):
        for s in states:
            if choice and norm(s) == norm(choice):
                return s
    return home or (states[0] if states else '')


def _forming(con, country, state, city):
    """Areas that have real shops but have not opened yet (so a trader or shopper sees how close they are)."""
    mv, mu = thresholds(con)
    rows = con.execute(f"""SELECT MIN(m.area) AS area, MIN(m.city) AS city, MIN(m.category) AS category, COUNT(DISTINCT m.trader_id)::int AS traders,
                             COUNT(DISTINCT m.trader_id) FILTER (WHERE u.is_verified)::int AS verified,
                             COUNT(DISTINCT m.trader_id) FILTER (WHERE NOT u.is_verified)::int AS unverified
                           {FROM_REAL} AND m.country=%s AND lower(m.state)=lower(%s)
                           GROUP BY lower(regexp_replace(m.city,'[^A-Za-z0-9]+',' ','g')), lower(regexp_replace(m.area,'[^A-Za-z0-9]+',' ','g')), lower(m.category)
                           HAVING NOT (COUNT(DISTINCT m.trader_id) FILTER (WHERE u.is_verified) >= %s AND COUNT(DISTINCT m.trader_id) FILTER (WHERE NOT u.is_verified) >= %s)
                           ORDER BY traders DESC LIMIT 12""", (country, state, mv, mu)).fetchall()
    out = []
    for r in rows:
        parts = [min(1, r['verified'] / mv) if mv else 1, min(1, r['unverified'] / mu) if mu else 1]
        out.append({'name': community_name(r['area'], r['category']), 'area': r['area'], 'city': r['city'], 'category': r['category'],
                    'traders': r['traders'], 'verified': r['verified'], 'unverified': r['unverified'], 'need_verified': mv, 'need_unverified': mu,
                    'progress': round(100 * min(parts)), 'target': mv})
    out.sort(key=lambda x: (norm(x['city']) != norm(city), -x['progress']))
    return out[:12]


@bp.get('/api/communities')
def overview():
    """Main Communities screen: the state's shop types, area communities near the shopper, and communities still forming."""
    with db() as con:
        user, country, city, home_state = _viewer(con)
        form_areas(con)
        states = _states(con, country)
        state = _pick_state(str(request.args.get('state', '')).strip(), states, home_state)
        if state and norm(state) not in [norm(s) for s in states]:
            states = states + [state]
        counts = {}
        for r in con.execute(f"""SELECT lower(m.category) AS k, COUNT(DISTINCT m.trader_id)::int AS traders,
                                   COUNT(DISTINCT lower(m.city))::int AS cities {FROM_REAL} AND m.country=%s AND lower(m.state)=lower(%s)
                                 GROUP BY lower(m.category)""", (country, state)).fetchall():
            counts[r['k']] = r
        areas = {}
        for r in con.execute("SELECT lower(category) AS k, COUNT(*)::int AS n FROM communities WHERE country=%s AND lower(state)=lower(%s) GROUP BY lower(category)", (country, state)).fetchall():
            areas[r['k']] = r['n']
        types = []
        for c in list_categories(con):
            k = c['name'].lower(); got = counts.get(k)
            types.append({'category': c['name'], 'traders': got['traders'] if got else 0, 'cities': got['cities'] if got else 0, 'areas': areas.get(k, 0)})
        types.sort(key=lambda t: (-t['traders'], t['category']))
        near = []
        for c in con.execute("SELECT * FROM communities WHERE country=%s AND lower(state)=lower(%s) ORDER BY (lower(city)=lower(%s)) DESC, created_at", (country, state, city)).fetchall():
            item, _ = card(con, c)
            item['near'] = bool(city) and norm(c['city']) == norm(city)
            near.append(item)
        forming = _forming(con, country, state, city)
        tmv, tmu = thresholds(con)
    return jsonify(state=state, states=states, city=city, types=types, areas=near[:12], forming=forming, target=tmv, need_unverified=tmu,
                   is_trader=bool(user and user['role'] == 'trader'))


@bp.get('/api/communities/type')
def type_page():
    """One shop type in one state: its cities, area communities, forming areas, and tabs for shops, products and what is hot."""
    category = clean(request.args.get('category'), 60); state = clean(request.args.get('state'), 80)
    tab = request.args.get('tab', 'shops')
    if not category or not state:
        return jsonify(error='Choose a state and a shop type.'), 400
    limit, offset = int_arg('limit', 20, 1, 40), int_arg('offset', 0, 0, 2000)
    tokens = norm(clean(request.args.get('q'), 60)).split()[:5]
    with db() as con:
        user, country, city, _ = _viewer(con)
        form_areas(con)
        where = f"{FROM_REAL} AND m.country=%s AND lower(m.state)=lower(%s) AND lower(m.category)=lower(%s)"
        cities = con.execute(f"""SELECT MIN(m.city) AS city, COUNT(DISTINCT m.trader_id)::int AS traders {where} GROUP BY lower(m.city) ORDER BY traders DESC LIMIT 30""", (country, state, category)).fetchall()
        areas = [card(con, c)[0] for c in con.execute("SELECT * FROM communities WHERE country=%s AND lower(state)=lower(%s) AND lower(category)=lower(%s) ORDER BY created_at", (country, state, category)).fetchall()]
        forming = [f for f in _forming(con, country, state, city) if norm(f['category']) == norm(category)]
        out = dict(category=category, state=state, traders=sum(c['traders'] for c in cities), cities=[dict(c) for c in cities], areas=areas,
                   forming=forming, target=thresholds(con)[0], need_unverified=thresholds(con)[1], tab=tab)
        if tab in ('products', 'hot'):
            ids = [r['trader_id'] for r in con.execute(f"SELECT DISTINCT m.trader_id {where}", (country, state, category)).fetchall()]
            if not ids:
                out.update(products=[], has_more=False)
            else:
                rows = {r['id']: r for r in con.execute(countries.scoped(PRODUCT_SELECT) + ' AND p.trader_id = ANY(%s)', (ids,)).fetchall()}
                if tab == 'hot':
                    order = [i for i, _, _ in hot_service.ranked(hot_service.hot_rows(con), country, city, state) if i in rows]
                else:
                    order = sorted(rows, key=lambda i: (-(rows[i]['like_count'] or 0), -i))
                if tokens:
                    scored = [(max(_score(tokens, f"{rows[i]['name']} {rows[i]['category']} {rows[i]['store_name'] or ''}"), _score(tokens, rows[i]['name'])), i) for i in order]
                    order = [i for sc, i in sorted((x for x in scored if x[0]), key=lambda x: -x[0])]
                out.update(products=[public_product_dict(rows[i]) for i in order[offset:offset + limit]], has_more=offset + limit < len(order))
        else:
            shops = con.execute(f"""SELECT u.username, u.store_name, u.profile_image, u.is_verified, m.city, m.area,
                                      (SELECT COUNT(*) FROM products p WHERE p.trader_id=u.id AND p.is_active)::int AS items
                                    {where} ORDER BY (lower(m.city)=lower(%s)) DESC, items DESC, u.store_name LIMIT %s OFFSET %s""",
                                (country, state, category, city, 300 if tokens else limit + 1, 0 if tokens else offset)).fetchall()
            if tokens:
                scored = sorted(((_score(tokens, f"{r['store_name']} {r['area']} {r['city']}"), r) for r in shops), key=lambda x: -x[0])
                shops = [r for sc, r in scored if sc][offset:offset + limit + 1]
            out.update(shops=[_shop(r) for r in shops[:limit]], has_more=len(shops) > limit)
    return jsonify(out)


def _shop(r):
    return {'username': r['username'], 'store_name': r['store_name'] or 'Trader shop', 'profile_image': r['profile_image'], 'verified': bool(r['is_verified']),
            'city': r['city'], 'area': r['area'], 'items': r['items']}


@bp.get('/api/communities/area/<slug>')
def area_page(slug):
    """An area community: its shops (area only, never an address), its products and what is hot there."""
    tab = request.args.get('tab', 'shops')
    limit, offset = int_arg('limit', 20, 1, 40), int_arg('offset', 0, 0, 2000)
    tokens = norm(clean(request.args.get('q'), 60)).split()[:5]          # a search inside this community (forgives typos)
    with db() as con:
        user, country, _, _ = _viewer(con)
        c = con.execute('SELECT * FROM communities WHERE slug=%s AND country=%s', (slug, country)).fetchone()
        if not c:
            return jsonify(error='This community was not found.'), 404
        item, ids = card(con, c)
        out = {'community': item, 'tab': tab}
        if tab == 'products' or tab == 'hot':
            if not ids:
                out.update(products=[], has_more=False)
            else:
                rows = {r['id']: r for r in con.execute(countries.scoped(PRODUCT_SELECT) + ' AND p.trader_id = ANY(%s)', (ids,)).fetchall()}
                if tab == 'hot':
                    order = [i for i, _, _ in hot_service.ranked(hot_service.hot_rows(con), country, c['city'], c['state']) if i in rows]
                else:
                    order = sorted(rows, key=lambda i: (-(rows[i]['like_count'] or 0), -i))
                if tokens:
                    scored = [(max(_score(tokens, f"{rows[i]['name']} {rows[i]['category']} {rows[i]['store_name'] or ''}"), _score(tokens, rows[i]['name'])), i) for i in order]
                    order = [i for sc, i in sorted((x for x in scored if x[0]), key=lambda x: -x[0])]
                page = order[offset:offset + limit]
                out.update(products=[public_product_dict(rows[i]) for i in page], has_more=offset + limit < len(order))
        else:
            shops = con.execute("""SELECT u.username, u.store_name, u.profile_image, u.is_verified, m.city, m.area,
                                     (SELECT COUNT(*) FROM products p WHERE p.trader_id=u.id AND p.is_active)::int AS items
                                   FROM communities c, community_members m JOIN users u ON u.id = m.trader_id
                                   WHERE c.id=%s AND m.trader_id = ANY(%s) AND """ + _member_match('m') + ' ORDER BY items DESC, u.store_name LIMIT %s OFFSET %s',
                                (c['id'], ids, 300 if tokens else limit + 1, 0 if tokens else offset)).fetchall() if ids else []
            if tokens:
                scored = sorted(((_score(tokens, f"{r['store_name']} {r['area']}"), r) for r in shops), key=lambda x: -x[0])
                shops = [r for sc, r in scored if sc][offset:offset + limit + 1]
            out.update(shops=[_shop(r) for r in shops[:limit]], has_more=len(shops) > limit)
        mine = None
        if user and user['role'] == 'trader':
            mine = bool(con.execute('SELECT 1 FROM community_members m, communities c WHERE c.id=%s AND m.trader_id=%s AND ' + _member_match('m'), (c['id'], user['id'])).fetchone())
        out['joined'] = mine
        out['target'] = thresholds(con)[0]
    return jsonify(out)


# ----------------------------------------------------------------------------- smart search
def _score(query_tokens, text):
    """0..1: every word of the search should match a word of the text, allowing small typos, prefixes and plurals."""
    words = norm(text).split()
    if not words or not query_tokens:
        return 0.0
    total = 0.0
    for q in query_tokens:
        best = 0.0
        for w in words:
            if w == q: s = 1.0
            elif len(q) >= 2 and w.startswith(q): s = 0.92
            elif len(q) >= 3 and q in w: s = 0.8
            else: s = difflib.SequenceMatcher(None, q, w).ratio() if len(q) >= 4 and q.isalpha() and w.isalpha() else 0.0
            if s > best: best = s
        if best < 0.75:
            return 0.0
        total += best
    return total / len(query_tokens)


_rows_cache = {}


def _search_rows(con, country):
    """The shops and places the search looks through. Kept for 30 seconds per country, so typing does not hit the database for every letter."""
    hit = _rows_cache.get(country)
    if hit and time.monotonic() - hit[0] < 30:
        return hit[1]
    rows = [dict(r) for r in con.execute(f"SELECT m.state, m.city, m.area, m.category, u.store_name, u.username {FROM_REAL} AND m.country=%s LIMIT 600", (country,)).fetchall()]
    _rows_cache[country] = (time.monotonic(), rows)
    return rows


@bp.get('/api/communities/search')
def search():
    """Search what the Communities screen shows: area communities, shop types, cities and areas, and shops. Forgives typos."""
    if too_many_requests('community_search', 90, 60):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    q = norm(clean(request.args.get('q'), 60))
    tokens = q.split()[:5]
    if not tokens:
        return jsonify(results=[])
    results = []
    with db() as con:
        user, country, city, home_state = _viewer(con)
        states = _states(con, country)
        state = _pick_state(clean(request.args.get('state'), 80), states, home_state)
        for c in con.execute('SELECT slug, name, city, area, category, state FROM communities WHERE country=%s', (country,)).fetchall():
            s = max(_score(tokens, c['name']), _score(tokens, f"{c['area']} {c['city']} {c['category']}"))
            if s: results.append((s + .05, {'kind': 'area', 'label': c['name'], 'sub': f"{c['city']}, {c['state']}", 'slug': c['slug']}))
        for c in list_categories(con):
            s = _score(tokens, c['name'])
            if s: results.append((s, {'kind': 'type', 'label': c['name'], 'sub': f'Shops in {state}' if state else 'Shop type', 'category': c['name'], 'state': state}))
        seen = set()
        for r in _search_rows(con, country):
            for label, sub, kind in ((r['area'], f"{r['city']}, {r['state']}", 'place'), (r['city'], r['state'], 'place')):
                key = (kind, norm(label), norm(sub))
                if key in seen: continue
                seen.add(key)
                s = _score(tokens, label)
                if s: results.append((s * .95, {'kind': 'place', 'label': label, 'sub': sub, 'state': r['state'], 'category': r['category'] if label == r['area'] else ''}))
            key = ('shop', r['username'])
            if key not in seen:
                seen.add(key)
                s = _score(tokens, r['store_name'] or '')
                if s: results.append((s * .9, {'kind': 'shop', 'label': r['store_name'], 'sub': f"{r['category']} · {r['area']}", 'username': r['username']}))
    results.sort(key=lambda x: -x[0])
    return jsonify(results=[r for _, r in results[:12]])


# ----------------------------------------------------------------------------- trader: join, leave, ask for more
def _allowed(con, trader_id):
    n = con.execute("SELECT COUNT(*)::int AS n FROM community_requests WHERE trader_id=%s AND status='approved'", (trader_id,)).fetchone()['n']
    return BASE_JOINS + n


def _membership(con, trader_id):
    out = []
    for m in con.execute('SELECT * FROM community_members WHERE trader_id=%s ORDER BY id', (trader_id,)).fetchall():
        row = con.execute("SELECT slug, name FROM communities WHERE area_key=%s", (area_key(m['country'], m['state'], m['city'], m['area'], m['category']),)).fetchone()
        n = con.execute(f"SELECT COUNT(DISTINCT m.trader_id)::int AS n {FROM_REAL} AND m.country=%s AND lower(m.state)=lower(%s) AND lower(m.city)=lower(%s) AND lower(m.area)=lower(%s) AND lower(m.category)=lower(%s)",
                        (m['country'], m['state'], m['city'], m['area'], m['category'])).fetchone()['n']
        counts = bool(con.execute(f"SELECT 1 {FROM_REAL} AND m.id=%s", (m['id'],)).fetchone())
        out.append({'id': m['id'], 'state': m['state'], 'city': m['city'], 'area': m['area'], 'category': m['category'], 'shop_name': m['shop_name'],
                    'counts': counts, 'traders_in_area': n, 'target': thresholds(con)[0], 'community': dict(row) if row else None,
                    'has_pin': m['latitude'] is not None})
    return out


@bp.get('/api/communities/mine')
@require_role('trader')
def mine():
    user = g.user
    with db() as con:
        allowed = _allowed(con, user['id'])
        joined = _membership(con, user['id'])
        pending = con.execute("SELECT id, reason, created_at FROM community_requests WHERE trader_id=%s AND status='pending'", (user['id'],)).fetchone()
        last = con.execute("SELECT status FROM community_requests WHERE trader_id=%s AND status<>'pending' ORDER BY id DESC LIMIT 1", (user['id'],)).fetchone()
        pick = con.execute('SELECT category FROM products WHERE trader_id=%s AND is_active GROUP BY category ORDER BY COUNT(*) DESC LIMIT 1', (user['id'],)).fetchone()
        addr = con.execute('SELECT address, area, city, state, latitude, longitude FROM trader_pickup_addresses WHERE trader_id=%s', (user['id'],)).fetchone()
        shop = con.execute('SELECT store_name FROM users WHERE id=%s', (user['id'],)).fetchone()
    try:
        from shipping import maps_service
        map_on = bool(maps_service.configured())
    except Exception:
        map_on = False
    prefill = {'shop_name': shop['store_name'] or '', 'category': pick['category'] if pick else '', 'city': addr['city'] if addr else '',
               'state': addr['state'] if addr else '', 'area': addr['area'] if addr else '', 'address': addr['address'] if addr else '',
               'latitude': addr['latitude'] if addr else None, 'longitude': addr['longitude'] if addr else None}
    return jsonify(memberships=joined, allowed=allowed, base=BASE_JOINS, prefill=prefill, map_enabled=map_on,
                   pending_request=({'created_at': iso(pending['created_at'])} if pending else None),
                   last_request=last['status'] if last else None,
                   can_request=len(joined) >= allowed and not pending)


def _number(value, low, high):
    if value in (None, ''):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError('The map pin is not valid.')
    if not low <= v <= high:
        raise ValueError('The map pin is not valid.')
    return v


@bp.post('/api/communities/join')
@require_role('trader')
def join():
    if too_many_requests('community_join', 20, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    user, data = g.user, json_body()
    state, city, area = clean(data.get('state'), 80), clean(data.get('city'), 80), clean(data.get('area'), 120)
    category, shop_name, address = clean(data.get('category'), 60), clean(data.get('shop_name'), 120), clean(data.get('address'), 300)
    if not (state and city and area and category):
        return jsonify(error='Please fill in the shop category, state, city and area.'), 400
    try:
        lat, lng = _number(data.get('latitude'), -90, 90), _number(data.get('longitude'), -180, 180)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    if (lat is None) != (lng is None):
        return jsonify(error='The map pin is not valid.'), 400
    with db() as con:
        cat = con.execute('SELECT name FROM categories WHERE LOWER(name)=LOWER(%s)', (category,)).fetchone()
        if not cat:
            return jsonify(error='Choose one of the shop categories from the list.'), 400
        country = con.execute('SELECT country FROM users WHERE id=%s', (user['id'],)).fetchone()['country']
        have = con.execute('SELECT id FROM community_members WHERE trader_id=%s AND category=%s', (user['id'], cat['name'])).fetchone()
        if not have and con.execute('SELECT COUNT(*)::int AS n FROM community_members WHERE trader_id=%s', (user['id'],)).fetchone()['n'] >= _allowed(con, user['id']):
            return jsonify(error=f'You can be in {_allowed(con, user["id"])} communities. Ask for approval to join more.', needs_approval=True), 409
        con.execute("""INSERT INTO community_members (trader_id, country, state, city, area, category, shop_name, address, latitude, longitude)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (trader_id, category) DO UPDATE SET state=EXCLUDED.state, city=EXCLUDED.city, area=EXCLUDED.area,
                         shop_name=EXCLUDED.shop_name, address=EXCLUDED.address, latitude=EXCLUDED.latitude, longitude=EXCLUDED.longitude""",
                    (user['id'], country, state, city, area, cat['name'], shop_name, address, lat, lng))
        form_areas(con, force=True)
        joined = _membership(con, user['id'])
    return jsonify(ok=True, memberships=joined)


@bp.delete('/api/communities/membership/<int:member_id>')
@require_role('trader')
def leave(member_id):
    with db() as con:
        gone = con.execute('DELETE FROM community_members WHERE id=%s AND trader_id=%s RETURNING id', (member_id, g.user['id'])).fetchone()
        if not gone:
            return jsonify(error='You are not in that community.'), 404
        joined = _membership(con, g.user['id'])
    return jsonify(ok=True, memberships=joined)


@bp.post('/api/communities/request-more')
@require_role('trader')
def request_more():
    reason = clean(json_body().get('reason'), 400)
    if len(reason) < 5:
        return jsonify(error='Tell us briefly why you need another community.'), 400
    with db() as con:
        have = con.execute('SELECT COUNT(*)::int AS n FROM community_members WHERE trader_id=%s', (g.user['id'],)).fetchone()['n']
        if have < _allowed(con, g.user['id']):
            return jsonify(error='You still have room to join, no approval needed.'), 400
        if con.execute("SELECT 1 FROM community_requests WHERE trader_id=%s AND status='pending'", (g.user['id'],)).fetchone():
            return jsonify(error='You already have a request waiting for approval.'), 409
        con.execute('INSERT INTO community_requests (trader_id, reason) VALUES (%s,%s)', (g.user['id'], reason))
    return jsonify(ok=True)


# ----------------------------------------------------------------------------- admin
@bp.get('/api/admin/communities/requests')
@require_perm('community.manage')
def admin_requests():
    with db() as con:
        rows = con.execute("""SELECT r.id, r.reason, r.status, r.created_at, u.id AS trader_id, u.username, u.store_name, u.country,
                                (SELECT COUNT(*) FROM community_members m WHERE m.trader_id=u.id)::int AS joined
                              FROM community_requests r JOIN users u ON u.id=r.trader_id WHERE r.status='pending' ORDER BY r.id LIMIT 100""").fetchall()
    return jsonify(requests=[{**{k: r[k] for k in ('id', 'reason', 'status', 'trader_id', 'username', 'store_name', 'country', 'joined')}, 'created_at': iso(r['created_at'])} for r in rows])


@bp.post('/api/admin/communities/requests/<int:rid>')
@require_perm('community.manage')
def admin_decide(rid):
    decision = str(json_body().get('decision', ''))
    if decision not in ('approved', 'rejected'):
        return jsonify(error='Choose approve or decline.'), 400
    with db() as con:
        row = con.execute("UPDATE community_requests SET status=%s, decided_by=%s, decided_at=NOW() WHERE id=%s AND status='pending' RETURNING id",
                          (decision, g.user['id'], rid)).fetchone()
    if not row:
        return jsonify(error='That request was already decided.'), 404
    return jsonify(ok=True)


@bp.get('/api/admin/communities/settings')
@require_perm('community.manage')
def admin_settings():
    with db() as con:
        mv, mu = thresholds(con)
        opened = con.execute('SELECT COUNT(*)::int AS n FROM communities').fetchone()['n']
    return jsonify(min_verified=mv, min_unverified=mu, opened=opened)


@bp.put('/api/admin/communities/settings')
@require_perm('community.manage')
def admin_save_settings():
    data = json_body()
    try:
        mv, mu = int(data.get('min_verified')), int(data.get('min_unverified'))
    except (TypeError, ValueError):
        return jsonify(error='Enter whole numbers.'), 400
    if not (0 <= mv <= 500 and 0 <= mu <= 500) or mv + mu < 1:
        return jsonify(error='Use numbers from 0 to 500, and at least 1 shop in total.'), 400
    with db() as con:
        con.execute("""INSERT INTO community_settings (id, min_verified, min_unverified) VALUES (1,%s,%s)
                       ON CONFLICT (id) DO UPDATE SET min_verified=EXCLUDED.min_verified, min_unverified=EXCLUDED.min_unverified""", (mv, mu))
        form_areas(con, force=True)          # a lower number may open communities that were waiting
    return jsonify(ok=True, min_verified=mv, min_unverified=mu)
