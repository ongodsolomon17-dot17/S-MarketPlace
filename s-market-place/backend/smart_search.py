"""Smart search: understands WHAT the shopper wants and WHERE, and ranks real shops and products by how close they are.

Locations come from real data only: the shops' registered pickup addresses (area, city, state, coordinates) and the
shopper's saved address or GPS. Nothing is guessed from the words of a query except places that exist in that data.
"""
import math
import re

from helpers import like_term
from hashtags import strip_hash

NEAR_KM, NEARBY_KM = 3.0, 15.0             # "nearest area" and "other nearby neighbourhoods" reach
NEAR_ME = re.compile(r"\b(near\s*me|nearby|near\s+by|around\s+me|close\s+to\s+me|closest|nearest|in\s+my\s+(?:area|location|neighbou?rhood|city)|my\s+area)\b")
SHOP_WORDS = {'shop', 'shops', 'store', 'stores', 'vendor', 'vendors', 'seller', 'sellers', 'trader', 'traders', 'market', 'markets'}
FILLER = {'in', 'at', 'near', 'around', 'me', 'my', 'the', 'for', 'a', 'an', 'of', 'to', 'find', 'best', 'good', 'area', 'and', 'with', 'from', 'state'}
MAX_CANDIDATES, MAX_SHOPS = 300, 80
SECTIONS = ('nearest', 'nearby', 'city', 'state', 'other')


def norm(value):
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9 ]', ' ', str(value or '').lower())).strip()


def distance_km(lat1, lng1, lat2, lng2):
    if None in (lat1, lng1, lat2, lng2):
        return None
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


def known_places(con):
    """Every area, city and state that has a registered shop: {normalised name: (kind, display name)}."""
    places = {}
    for row in con.execute("""SELECT DISTINCT a.area, a.city, a.state FROM trader_pickup_addresses a
                              JOIN users u ON u.id = a.trader_id WHERE u.role = 'trader'""").fetchall():
        for kind, value in (('state', row['state']), ('city', row['city']), ('area', row['area'])):
            key = norm(re.sub(r'\bstate\b', '', str(value or ''), flags=re.I))
            if key and key not in places:
                places[key] = (kind, str(value).strip())
    return places


def parse_query(text, places):
    """Split "cosmetic shops in Lagos" into terms=['cosmetic'], place=('state','Lagos'), shops_intent=True."""
    low = norm(text.replace('#', ' #').replace('#', ''))
    raw_hash = [strip_hash(w) for w in text.lower().split() if w.startswith('#')]
    near_me = bool(NEAR_ME.search(text.lower()))
    low = norm(NEAR_ME.sub(' ', text.lower().replace('#', '')))
    words = low.split()
    place = None
    for i, word in enumerate(words):                       # "in <place>" where <place> is a real registered area, city or state
        if word in ('in', 'at', 'around', 'within') and i + 1 < len(words):
            for size in (3, 2, 1):
                phrase = ' '.join(words[i + 1:i + 1 + size])
                if len(words[i + 1:i + 1 + size]) == size and phrase in places:
                    place = places[phrase]
                    words = words[:i] + words[i + 1 + size:]
                    break
            if place:
                break
    shops_intent = any(w in SHOP_WORDS for w in words)
    terms = [w for w in words if w not in SHOP_WORDS and w not in FILLER][:5]
    for tag in raw_hash:                                    # #skincare is searched as the word skincare
        if tag and tag not in terms and len(terms) < 5:
            terms.append(norm(tag))
    return {'terms': [t for t in terms if t], 'place': place, 'near_me': near_me, 'shops_intent': shops_intent}


def product_match_sql(terms, p='p', u='u'):
    """Every term must match the product, its shop's name/tags or one of the product's hashtags."""
    sql, params = '', []
    for word in terms:
        like = like_term(word)
        sql += (f' AND ({p}.name ILIKE %s OR {p}.description ILIKE %s OR {p}.category ILIKE %s OR {u}.store_name ILIKE %s OR {u}.username ILIKE %s'
                f' OR EXISTS (SELECT 1 FROM unnest({p}.hashtags) h WHERE h LIKE %s) OR EXISTS (SELECT 1 FROM unnest({u}.shop_hashtags) h WHERE h LIKE %s))')
        params += [like] * 5 + [like_term(word.replace(' ', ''))] * 2
    return sql, params


def relevance(row, terms):
    """Words in the name count most, then hashtags, category, the shop's own tags, then description / shop name."""
    name, desc, cat = norm(row['name']), norm(row['description']), norm(row['category'])
    tags, shop_tags = list(row.get('hashtags') or []), list(row.get('shop_hashtags') or [])
    score = 0.0
    for word in terms:
        flat = word.replace(' ', '')
        if word in name:
            score += 3
        elif any(flat in t for t in tags):
            score += 2.5
        elif word in cat:
            score += 2
        elif any(flat in t for t in shop_tags):
            score += 1.5
        elif word in desc or word in norm(row.get('store_name')):
            score += 1
    return score


def customer_location(con, user, lat, lng, area, city, state):
    """Where the shopper is: GPS they sent now, else their saved address. Returns dict (known False when neither exists)."""
    loc = {'known': False, 'source': 'none', 'lat': None, 'lng': None, 'area': '', 'city': '', 'state': ''}
    if lat is not None and lng is not None:
        loc.update(known=True, source='gps', lat=lat, lng=lng, area=area, city=city, state=state)
        if not (city and state):                            # name the place from the closest registered shop (real data, not a guess)
            best = None
            for row in con.execute('SELECT area, city, state, latitude, longitude FROM trader_pickup_addresses').fetchall():
                d = distance_km(lat, lng, row['latitude'], row['longitude'])
                if d is not None and (best is None or d < best[0]):
                    best = (d, row)
            if best and best[0] <= 25:
                loc['city'], loc['state'] = loc['city'] or best[1]['city'], loc['state'] or best[1]['state']
                if best[0] <= NEAR_KM and not loc['area']:
                    loc['area'] = best[1]['area']
    elif user:
        row = con.execute("""SELECT area, city, state, latitude, longitude FROM saved_addresses
                             WHERE user_id = %s AND latitude IS NOT NULL ORDER BY is_default DESC, id DESC LIMIT 1""", (user['id'],)).fetchone()
        if row:
            loc.update(known=True, source='saved', lat=row['latitude'], lng=row['longitude'],
                       area=row['area'] or '', city=row['city'] or '', state=row['state'] or '')
    return loc


def place_section(shop, loc, place):
    """Which geographic section a shop belongs to (index into SECTIONS), plus its distance in km."""
    d = distance_km(loc['lat'], loc['lng'], shop['latitude'], shop['longitude']) if loc['known'] else None
    if not shop.get('city') and not shop.get('state') and d is None:
        return 4, None
    same_area = bool(shop['area'] and loc['area'] and norm(shop['area']) == norm(loc['area']))
    if same_area or (d is not None and d <= NEAR_KM):
        return 0, d
    if d is not None and d <= NEARBY_KM:
        return 1, d
    if shop['city'] and loc['city'] and norm(shop['city']) == norm(loc['city']):
        return 2, d
    if shop['state'] and loc['state'] and norm(shop['state']) == norm(loc['state']):
        return 3, d
    return 4, d


def find_shops(con, terms, place):
    """Shops that really match: they sell something matching, or their own name / tags match every word."""
    psql, pparams = product_match_sql(terms)
    shop_text, sparams = '', []
    for word in terms:
        shop_text += ' AND (u.store_name ILIKE %s OR u.username ILIKE %s OR u.store_description ILIKE %s OR EXISTS (SELECT 1 FROM unnest(u.shop_hashtags) h WHERE h LIKE %s))'
        sparams += [like_term(word)] * 3 + [like_term(word.replace(' ', ''))]
    where_place, wparams = '', []
    if place:
        column = {'area': 'a.area', 'city': 'a.city', 'state': 'a.state'}[place[0]]
        where_place, wparams = f' AND lower(regexp_replace({column}, \'\\s*state$\', \'\', \'i\')) = lower(%s)', [re.sub(r'\s*state$', '', place[1], flags=re.I)]
    sql = f"""SELECT u.id, u.username, u.store_name, u.first_name, u.profile_image, u.banner_image, u.is_verified, u.shop_hashtags,
                     (SELECT ROUND(AVG(stars)::numeric, 1) FROM trader_ratings WHERE trader_id = u.id) AS rating,
                     (SELECT COUNT(*) FROM trader_ratings WHERE trader_id = u.id)::int AS rating_count,
                     a.area, a.city, a.state, a.latitude, a.longitude,
                     (SELECT COUNT(*) FROM products p WHERE p.trader_id = u.id AND p.is_active AND p.stock > 0 {psql})::int AS matched,
                     (SELECT COUNT(*) FROM products p WHERE p.trader_id = u.id AND p.is_active AND p.stock > 0)::int AS total
              FROM users u LEFT JOIN trader_pickup_addresses a ON a.trader_id = u.id
              WHERE u.role = 'trader' {where_place}
                AND (EXISTS (SELECT 1 FROM products p WHERE p.trader_id = u.id AND p.is_active AND p.stock > 0 {psql})
                     OR (TRUE {shop_text}))
                AND EXISTS (SELECT 1 FROM products p WHERE p.trader_id = u.id AND p.is_active AND p.stock > 0)
              LIMIT 400"""
    params = [*pparams, *wparams, *pparams, *sparams]
    return [dict(r) for r in con.execute(sql, params).fetchall()]


def build_sections(shops, loc, place):
    """Order shops into the five sections (nearest area, nearby areas, city, state, other states), each sorted by distance."""
    placed = []
    for shop in shops:
        index, d = place_section(shop, loc, place)
        placed.append((index, d, shop))
    if place:                                               # the shopper named a place: only that place, grouped by area
        groups = {}
        for index, d, shop in placed:
            groups.setdefault(shop['area'] or place[1], []).append((d, shop))
        out = []
        for area, items in sorted(groups.items(), key=lambda kv: (min((x[0] for x in kv[1] if x[0] is not None), default=9999), kv[0])):
            items.sort(key=lambda x: (x[0] is None, x[0] or 0, -x[1]['matched']))
            out.append({'key': 'place', 'title': f"{place[1].upper()} — {area}", 'shops': [s for _, s in items], 'dist': {s['id']: d for d, s in items}})
        return out
    if not loc['known']:
        items = sorted(placed, key=lambda x: (-x[2]['matched'], x[2]['store_name'] or ''))
        return [{'key': 'all', 'title': 'MATCHING SHOPS', 'shops': [s for _, _, s in items], 'dist': {}}] if items else []
    out = []
    for index, key in enumerate(SECTIONS):
        items = sorted([(d, s) for i, d, s in placed if i == index], key=lambda x: (x[0] is None, x[0] or 0, -x[1]['matched']))
        if not items:
            continue
        if key == 'nearest':
            area = loc['area'] or items[0][1]['area'] or 'your area'
            title = f'NEAREST AREA — {area}'
        elif key == 'nearby':
            title = 'OTHER NEARBY AREAS'
        elif key == 'city':
            title = f"CITY — {loc['city']}"
        elif key == 'state':
            title = f"STATE — {loc['state']}" + ('' if re.search(r'state$', loc['state'] or '', re.I) else ' State')
        else:
            title = 'OTHER STATES'
        out.append({'key': key, 'title': title, 'shops': [s for _, s in items], 'dist': {s['id']: d for d, s in items}})
    return out
