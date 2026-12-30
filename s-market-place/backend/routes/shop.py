"""What shoppers see: the "For you" feed, product lists and details, categories, shops and tracking."""
import random
import re

from flask import Blueprint, jsonify, request

import countries
import feed
import hot_service
import maintenance
from auth import current_user, visitor_id
from categories import list_categories
from database import db
import smart_search
from routes.discovery import record_search
from hashtags import strip_hash
from helpers import (TOO_MANY_MESSAGE, int_arg, json_body, like_term, public_product_dict, search_tokens, too_many_requests)

bp = Blueprint('shop', __name__)

# Columns every product list needs: the product plus its shop's name.
PRODUCT_SELECT = ('SELECT p.*, u.country AS shop_country, u.store_name, u.username AS trader_username, u.is_verified AS trader_verified, '
                  '(u.vacation_on AND (u.vacation_until IS NULL OR u.vacation_until > NOW())) AS on_vacation, '
                  "(u.delivery_mode = 'dynamic' AND COALESCE((SELECT cs.dynamic_delivery_on FROM country_settings cs WHERE cs.country = u.country), FALSE) AND COALESCE(p.delivery_kind, 'dynamic') IN ('dynamic', 'per_km')) AS dynamic_delivery, "
                  '(SELECT COUNT(*) FROM product_likes l WHERE l.product_id = p.id)::int AS like_count, '
                  '(SELECT ROUND(AVG(r.stars)::numeric, 1) FROM trader_ratings r JOIN order_items oi ON oi.id = r.order_item_id WHERE oi.product_id = p.id) AS rating, '
                  '(SELECT COUNT(*) FROM trader_ratings r JOIN order_items oi ON oi.id = r.order_item_id WHERE oi.product_id = p.id)::int AS rating_count '
                  'FROM products p JOIN users u ON u.id = p.trader_id WHERE p.is_active')


# ----------------------------------------------------------------------------- the "For you" feed
@bp.get('/api/feed')
def for_you_feed():
    """A personalised page of products. `seed` keeps paging stable; a new seed reshuffles the mix."""
    maintenance.run_periodically()
    seed = re.sub(r'[^A-Za-z0-9]', '', request.args.get('seed', ''))[:20] or str(random.randrange(10 ** 9))
    limit, offset = int_arg('limit', 24, 1, 48), int_arg('offset', 0, 0, feed.FEED_LENGTH)
    user = current_user()
    with db() as con:
        rows, has_more = feed.feed_page(con, user['id'] if user else None, visitor_id(), seed, offset, limit)
    return jsonify(products=[public_product_dict(row) for row in rows], has_more=has_more, seed=seed)


@bp.get('/api/hot')
def hot_products():
    """Hot right now, nearest first: the shopper's city, then state, then country (see hot_service)."""
    limit, offset = int_arg('limit', 24, 1, 48), int_arg('offset', 0, 0, hot_service.MAX_LIST)
    user = current_user()
    country = countries.viewer_country(user)
    with db() as con:
        city, state = hot_service.viewer_place(con, user)
        order = hot_service.ranked(hot_service.hot_rows(con), country, city, state)
        ids = [i for i, _, _ in order]
        scope = {i: s for i, s, _ in order}
        rows = {r['id']: r for r in con.execute(countries.scoped(PRODUCT_SELECT) + ' AND p.stock > 0 AND p.id = ANY(%s)', (ids,)).fetchall()} if ids else {}
    visible = [i for i in ids if i in rows]                      # only shops this shopper may see
    page = visible[offset:offset + limit]
    products = []
    for i in page:
        item = public_product_dict(rows[i]); item['hot_scope'] = scope[i]; products.append(item)
    return jsonify(products=products, has_more=offset + limit < len(visible),
                   places={'city': city.strip(), 'state': state.strip(), 'country': countries.CATALOGUE.get(country, (country.upper(),))[0]})


@bp.post('/api/interactions')
def track_interaction():
    """Remember a product view, an add-to-cart or a category tap so the feed can adapt."""
    if too_many_requests('interactions', 120, 60):
        return jsonify(error='Slow down a little.'), 429
    data = json_body()
    kind = str(data.get('kind', ''))
    if kind not in ('view', 'cart', 'category'):          # purchases are recorded by the server, never the browser
        return jsonify(error='Unknown interaction.'), 400
    user = current_user()
    user_id = user['id'] if user else None

    with db() as con:
        if kind == 'category':
            row = con.execute('SELECT name FROM categories WHERE LOWER(name)=LOWER(%s)', (str(data.get('category', '')),)).fetchone()
            if not row:
                return jsonify(error='Unknown category.'), 400
            feed.record_interaction(con, user_id, visitor_id(), 'category', category=row['name'])
        else:
            try:
                product_id = int(data.get('product_id'))
            except (TypeError, ValueError):
                return jsonify(error='A product is required.'), 400
            product = con.execute('SELECT id, trader_id, category FROM products WHERE id=%s AND is_active', (product_id,)).fetchone()
            if not product:
                return jsonify(error='Product not found.'), 404
            feed.record_interaction(con, user_id, visitor_id(), kind, product=product)
    return jsonify(ok=True)


# ----------------------------------------------------------------------------- smart search (what + where)
def _coordinate(value, low, high):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if low <= number <= high else None


@bp.post('/api/search')
def smart_search_route():
    """"Cosmetic shops near me", "ankara in Lagos", "#skincare": shops in geographic sections plus ranked products.

    POST so the shopper's GPS point never lands in a URL or a server log. Nothing about the position is stored.
    """
    if too_many_requests('smart-search', 120, 600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    data = json_body()
    text = str(data.get('q', '')).strip()[:120]
    limit, offset = max(1, min(60, int(data.get('limit') or 24))), max(0, min(10000, int(data.get('offset') or 0)))
    category = str(data.get('category', '')).strip()
    sort = str(data.get('sort', '') or '').strip().lower()
    if sort not in ('hot', 'new', 'random'):
        sort = ''
    seed = int(data.get('seed') or 0) % 1000003 if str(data.get('seed') or '0').lstrip('-').isdigit() else 0
    lat, lng = _coordinate(data.get('lat'), -90, 90), _coordinate(data.get('lng'), -180, 180)
    if lat is None or lng is None:
        lat = lng = None
    clip = lambda key: str(data.get(key, '') or '').strip()[:80]
    user = current_user()
    with db() as con:
        parsed = smart_search.parse_query(text, smart_search.known_places(con))
        loc = smart_search.customer_location(con, user, lat, lng, clip('area'), clip('city'), clip('state'))
        terms, place = parsed['terms'], parsed['place']

        shop_sections = []
        if text and (terms or parsed['near_me'] or parsed['shops_intent'] or place):
            shops = smart_search.find_shops(con, terms, place)
            shop_sections = smart_search.build_sections(shops, loc, place)
            shop_ids = [s['id'] for sec in shop_sections for s in sec['shops']][:smart_search.MAX_SHOPS]
        else:
            shop_ids = []

        psql, pparams = smart_search.product_match_sql(terms)
        select = countries.scoped(PRODUCT_SELECT).replace(' FROM products p JOIN users u ON u.id = p.trader_id WHERE',
                                        ', u.shop_hashtags, a.area AS shop_area, a.city AS shop_city, a.state AS shop_state, a.latitude AS shop_lat, a.longitude AS shop_lng '
                                        'FROM products p JOIN users u ON u.id = p.trader_id LEFT JOIN trader_pickup_addresses a ON a.trader_id = u.id WHERE')
        sql, params = select + ' AND p.stock > 0' + psql, list(pparams)
        if category and category.lower() != 'all':
            sql += ' AND LOWER(p.category) = LOWER(%s)'
            params.append(category)
        if place:
            column = {'area': 'a.area', 'city': 'a.city', 'state': 'a.state'}[place[0]]
            sql += f" AND lower(regexp_replace({column}, '\\s*state$', '', 'i')) = lower(%s)"
            params.append(re.sub(r'\s*state$', '', place[1], flags=re.I))
        if not terms and not place and not parsed['near_me'] and not parsed['shops_intent']:
            rows = []
        else:
            rows = con.execute(sql + f' ORDER BY p.id DESC LIMIT {smart_search.MAX_CANDIDATES}', params).fetchall()

        # Shop pictures: up to 3 matching products per shop
        sample = {}
        for row in rows:
            if row['trader_id'] in shop_ids and len(sample.setdefault(row['trader_id'], [])) < 3:
                sample[row['trader_id']].append({'id': row['id'], 'name': row['name'], 'image': row['image']})

    ranked = []
    hot = hot_service.hot_ids() if sort == 'hot' else set()
    for row in rows:
        row = dict(row)
        index, d = smart_search.place_section({'area': row['shop_area'], 'city': row['shop_city'], 'state': row['shop_state'],
                                               'latitude': row['shop_lat'], 'longitude': row['shop_lng']}, loc, place) if loc['known'] else (4, None)
        geo = {0: 4, 1: 3, 2: 2, 3: 1, 4: 0}[index] * 1.5            # nearer shops rank higher
        score = smart_search.relevance(row, terms) + geo + (4 if row['id'] in hot else 0)      # Hot lifts trending products, relevance still leads
        ranked.append((-score, d if d is not None else 1e9, -row['id'], row, d, index))
    if sort == 'new':
        ranked.sort(key=lambda x: x[2])
    elif sort == 'random':
        rng = random.Random(seed)
        rng.shuffle(ranked)
    else:
        ranked.sort(key=lambda x: x[:3])
    page = ranked[offset:offset + limit]
    products = []
    for _, _, _, row, d, index in page:
        item = public_product_dict(row)
        for private in ('shop_lat', 'shop_lng', 'shop_hashtags', 'shop_area', 'shop_city', 'shop_state'):
            item.pop(private, None)
        item['shop_area'] = row['shop_area'] or ''
        item['distance_km'] = round(d, 1) if d is not None else None
        item['geo_section'] = smart_search.SECTIONS[index] if loc['known'] else None
        products.append(item)

    out_sections = []
    for sec in shop_sections:
        shops = []
        for s in sec['shops'][:smart_search.MAX_SHOPS]:
            d = sec['dist'].get(s['id'])
            shops.append({'id': s['id'], 'username': s['username'], 'store_name': s['store_name'] or s['first_name'], 'profile_image': s['profile_image'],
                          'is_verified': bool(s['is_verified']), 'banner_image': s.get('banner_image') or '',
                          'rating': float(s['rating']) if s.get('rating') is not None else None, 'rating_count': s.get('rating_count') or 0, 'area': s['area'] or '', 'city': s['city'] or '', 'state': s['state'] or '',
                          'distance_km': round(d, 1) if d is not None else None, 'matched_products': s['matched'], 'product_count': s['total'],
                          'hashtags': list(s['shop_hashtags'] or [])[:5], 'sample': sample.get(s['id'], [])})
        out_sections.append({'key': sec['key'], 'title': sec['title'], 'shops': shops})
    # Aggregated visibility counters for the traders shown (never the words searched, the shopper or their position)
    geo_search = bool(parsed['near_me'] or place)
    flat = [t.replace(' ', '') for t in terms]
    def tag_hit(tags, name):
        return any(f in t for f in flat for t in (tags or [])) and not any(w in norm_text(name) for w in terms)
    norm_text = smart_search.norm
    shop_hits = [(sh['id'], tag_hit(sh['shop_hashtags'], sh['store_name']), geo_search)
                 for sec in shop_sections for sh in sec['shops'][:smart_search.MAX_SHOPS] if not (user and user['id'] == sh['id'])] if offset == 0 else []
    product_hits = [(row['trader_id'], row['id'], tag_hit(row['hashtags'], row['name']), geo_search)
                    for _, _, _, row, _, _ in page if not (user and user['id'] == row['trader_id'])]
    if shop_hits or product_hits:
        with db() as con:
            record_search(con, shop_hits, product_hits)
    return jsonify(
        query={'text': text, 'terms': terms, 'near_me': parsed['near_me'], 'shops_intent': parsed['shops_intent'],
               'place': {'kind': place[0], 'name': place[1]} if place else None},
        location={'known': loc['known'], 'source': loc['source'], 'area': loc['area'], 'city': loc['city'], 'state': loc['state']},
        needs_location=bool((parsed['near_me'] or parsed['shops_intent']) and not loc['known'] and not place),
        shop_sections=out_sections, products=products, total=len(ranked), sort=sort or 'relevance', has_more=len(ranked) > offset + limit)


# ----------------------------------------------------------------------------- products
@bp.get('/api/products')
def list_products():
    """Search and filter products. Several words must ALL match (name, description, category or shop)."""
    maintenance.run_periodically()
    category = request.args.get('category', '').strip()
    query, trader = request.args.get('q', '').strip(), request.args.get('trader', '').strip()
    limit, offset = int_arg('limit', 24, 1, 100), int_arg('offset', 0, 0, 100000)

    sql, params = countries.scoped(PRODUCT_SELECT), []
    if 'ids' in request.args:                                   # used by the cart to load only what it needs
        ids = [int(x) for x in request.args['ids'].split(',') if x.strip().isdigit()][:100]
        if not ids:
            return jsonify(products=[], has_more=False)
        sql += ' AND p.id = ANY(%s)'
        params.append(ids)
    else:
        sql += ' AND p.stock > 0'                               # sold-out items are never listed (the cart still loads them by id)
    if category and category.lower() != 'all':
        sql += ' AND LOWER(p.category) = LOWER(%s)'
        params.append(category)
    if trader:
        sql += ' AND LOWER(u.username) = LOWER(%s)'
        params.append(trader)

    # Every search word has to appear somewhere. Matches in the name rank above category, above the rest.
    order_sql, order_params = 'p.id DESC', []
    tokens = search_tokens(query)
    if tokens:
        relevance = []
        for word in tokens:
            word = strip_hash(word)
            sql += (' AND (p.name ILIKE %s OR p.description ILIKE %s OR p.category ILIKE %s OR u.store_name ILIKE %s OR u.username ILIKE %s'
                    ' OR EXISTS (SELECT 1 FROM unnest(p.hashtags) h WHERE h LIKE %s) OR EXISTS (SELECT 1 FROM unnest(u.shop_hashtags) h WHERE h LIKE %s))')
            params += [like_term(word)] * 5 + [like_term(word)] * 2
            relevance.append('(CASE WHEN p.name ILIKE %s THEN 3 WHEN p.category ILIKE %s THEN 2 ELSE 1 END)')
            order_params += [like_term(word)] * 2
        order_sql = ' + '.join(relevance) + ' DESC, p.id DESC'

    # The shopper's choice: "random" mixes the list (the same seed keeps pages stable), "new" is newest first.
    # Without `sort` the order is as before (best search match first, otherwise newest).
    sort = request.args.get('sort', '')
    if sort == 'new':
        order_sql, order_params = 'p.id DESC', []
    elif sort == 'random':
        seed = re.sub(r'[^A-Za-z0-9]', '', request.args.get('seed', ''))[:20] or '0'
        order_sql = (order_sql.replace(' DESC, p.id DESC', ' DESC, ') if tokens else '') + 'md5(p.id::text || %s)'
        order_params = [*order_params, seed]

    sql += f' ORDER BY {order_sql} LIMIT %s OFFSET %s'
    with db() as con:
        rows = con.execute(sql, [*params, *order_params, limit + 1, offset]).fetchall()
    return jsonify(products=[public_product_dict(row) for row in rows[:limit]], has_more=len(rows) > limit)


@bp.get('/api/products/<int:product_id>')
def product_detail(product_id):
    """One product with its full description (the shop page opens this when a shopper taps an item)."""
    with db() as con:
        row = con.execute(countries.scoped(PRODUCT_SELECT) + ' AND p.id = %s', (product_id,)).fetchone()
    if not row:
        return jsonify(error='This product is no longer available.'), 404
    return jsonify(product=public_product_dict(row))


@bp.get('/api/products/<int:product_id>/related')
def related_products(product_id):
    """"More items for you" under an opened product.

    The first row belongs to the product's own shop (`row` = how many cards fit across the shopper's
    screen). If that shop can't fill the row, other shops' items from the same category complete it.
    After the first row: more of the same category, then the rest of the shop, then everything else.
    """
    limit, row = int_arg('limit', 12, 1, 36), int_arg('row', 2, 1, 12)
    with db() as con:
        current = con.execute('SELECT category, trader_id FROM products WHERE id=%s AND is_active', (product_id,)).fetchone()
        if not current:
            return jsonify(products=[])
        shop, category = current['trader_id'], current['category']

        def pick(condition, params, order='p.id DESC', order_params=()):
            return con.execute(f'{countries.scoped(PRODUCT_SELECT)} AND p.stock > 0 AND p.id <> %s AND {condition} ORDER BY {order} LIMIT %s',
                               (product_id, *params, *order_params, limit)).fetchall()

        own = pick('p.trader_id = %s', (shop,), '(p.category = %s) DESC, p.id DESC', (category,))
        similar = pick('p.trader_id <> %s AND p.category = %s', (shop, category))
        others = pick('p.trader_id <> %s AND p.category <> %s', (shop, category))

    first_row = own[:row]
    first_row += similar[:row - len(first_row)]
    first_row += others[:row - len(first_row)]                # only when the category can't complete the row either
    used = {item['id'] for item in first_row}
    rest = [item for item in (*similar, *own, *others) if item['id'] not in used]
    return jsonify(products=[public_product_dict(item) for item in (first_row + rest)[:limit]])


# ----------------------------------------------------------------------------- categories and shops
@bp.get('/api/categories')
def categories():
    """All categories (for a trader choosing one) or only those that have products (`?used=1`, for shoppers)."""
    with db() as con:
        return jsonify(categories=list_categories(con, used_only=request.args.get('used') == '1'))


# ----------------------------------------------------------------------------- the category tabs beside "For you"
RECENT_TABS, POPULAR_TABS, VIEWS_FOR_A_TAB = 4, 5, 2


def _tab_owner():
    """(owner key, SQL condition, value) for the person or guest asking, or (None, None, None)."""
    user = current_user()
    if user:
        return f"u:{user['id']}", 'i.user_id = %s', user['id']
    visitor = visitor_id()
    if visitor:
        return f'v:{visitor}', "i.user_id IS NULL AND i.visitor_id = %s", visitor
    return None, None, None


@bp.get('/api/categories/tabs')
def category_tabs():
    """Up to 4 categories this person looked at lately (opened at least twice, newest first), then up to 5
    that the whole marketplace views most. Only categories with something to buy are offered."""
    owner, clause, value = _tab_owner()
    with db() as con:
        used = list_categories(con, used_only=True)
        names = [category['name'] for category in used]
        recent = []
        if owner:
            reset = con.execute('SELECT cleared_at FROM category_tab_resets WHERE owner=%s', (owner,)).fetchone()
            recent = [row['category'] for row in con.execute(
                f"""SELECT i.category FROM interactions i
                    WHERE {clause} AND i.category = ANY(%s) AND i.kind IN ('view','category')
                      AND (%s::timestamptz IS NULL OR i.created_at > %s)
                    GROUP BY i.category HAVING COUNT(*) >= {VIEWS_FOR_A_TAB}
                    ORDER BY MAX(i.created_at) DESC, MAX(i.id) DESC LIMIT {RECENT_TABS}""",
                (value, names, reset and reset['cleared_at'], reset and reset['cleared_at'])).fetchall()]
        views = {row['category']: row['n'] for row in con.execute(
            """SELECT category, COUNT(*)::int AS n FROM interactions
               WHERE category = ANY(%s) AND kind IN ('view','category') AND created_at > NOW() - INTERVAL '30 days'
               GROUP BY category""", (names,)).fetchall()}
    # a quiet marketplace: categories with the most products fill the remaining places
    ranked = sorted(used, key=lambda c: (-views.get(c['name'], 0), -c.get('product_count', 0), c['name']))
    popular = [c['name'] for c in ranked if c['name'] not in recent][:POPULAR_TABS]
    return jsonify(recent=recent, popular=popular)


@bp.delete('/api/categories/tabs')
def clear_category_tabs():
    """The x at the end of the row: forget the recently viewed tabs and start afresh."""
    if too_many_requests('category-tabs', 30, 600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    owner, _clause, _value = _tab_owner()
    if owner:
        with db() as con:
            con.execute("""INSERT INTO category_tab_resets(owner) VALUES(%s)
                           ON CONFLICT (owner) DO UPDATE SET cleared_at = NOW()""", (owner,))
    return jsonify(message='Category tabs cleared.')


@bp.get('/api/traders')
def list_traders():
    """Find trader shops by shop name, username or first name."""
    term = like_term(request.args.get('q', '').strip())
    with db() as con:
        rows = con.execute("""SELECT u.id, u.first_name, u.last_name, u.username, u.store_name, u.store_description,
                  u.profile_image, u.banner_image, u.is_verified, COUNT(p.id)::int AS product_count,
                  (SELECT area FROM trader_pickup_addresses WHERE trader_id = u.id LIMIT 1) AS area,
                  (SELECT city FROM trader_pickup_addresses WHERE trader_id = u.id LIMIT 1) AS city,
                  (SELECT ROUND(AVG(stars)::numeric, 1) FROM trader_ratings WHERE trader_id = u.id) AS rating,
                  (SELECT COUNT(*) FROM trader_ratings WHERE trader_id = u.id)::int AS rating_count
           FROM users u LEFT JOIN products p ON p.trader_id = u.id AND p.is_active AND p.stock > 0
           WHERE u.role = 'trader' AND (u.store_name ILIKE %s OR u.username ILIKE %s OR u.first_name ILIKE %s)
           GROUP BY u.id ORDER BY u.store_name LIMIT 100""", (term, term, term)).fetchall()
    out = [dict(row) for row in rows]
    for row in out:
        row['rating'] = float(row['rating']) if row['rating'] is not None else None
    return jsonify(out)
