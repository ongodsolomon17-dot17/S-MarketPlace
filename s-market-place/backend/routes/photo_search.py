"""Search by photo (see photo_search_service for the rules)."""
import io

from flask import Blueprint, current_app, g, jsonify, request

import photo_search_service as ps
import visual_search_service as vs
from auth import require_login, require_role
from categories import list_categories
from database import db
from helpers import TOO_MANY_MESSAGE, too_many_requests
from routes.ai_image import _prepare_image

def _saved_photo(url):
    """Bytes of one of OUR saved product pictures (https, our Cloudinary account, our folder). Nothing else is ever fetched."""
    import cloudinary
    import ai_image_service as ai
    from urllib.parse import urlparse
    parsed = urlparse(str(url or '').strip())
    cloud = (cloudinary.config().cloud_name or '').strip()
    if parsed.scheme != 'https' or parsed.hostname != 'res.cloudinary.com' or not cloud or not parsed.path.startswith(f'/{cloud}/image/upload/') or '/s-market-place/' not in parsed.path:
        raise ValueError('Add the main photo first.')
    try:
        data, _ = ai._download(url, ['res.cloudinary.com'])
    except ai.ProviderFailed as error:
        raise ValueError('We could not read that photo. Upload it again.') from error
    return data


bp = Blueprint('photo_search', __name__)


def _settings(con):
    row = con.execute('SELECT photo_search, photo_search_daily FROM ai_image_settings WHERE id=1').fetchone()
    return (bool(row['photo_search']), int(row['photo_search_daily'])) if row else (False, 15)


def engine_settings(con):
    """(engine, min_similarity) - engine is 'vision' (names the product), 'roboflow' or 'siglip' (finds look-alikes)."""
    row = con.execute('SELECT photo_search_engine, visual_min_similarity FROM ai_image_settings WHERE id=1').fetchone()
    engine = row['photo_search_engine'] if row and row['photo_search_engine'] in ('vision',) + vs.ENGINES else 'vision'
    return engine, float(row['visual_min_similarity']) if row else 0.6


def engine_ready(con, engine):
    return ps.ready() if engine == 'vision' else bool(vs.ready(engine) and vs.pgvector_ready(con))


@bp.get('/api/photo-search/config')
def config():
    with db() as con:
        on, daily = _settings(con)
        engine, _ = engine_settings(con)
        live = bool(on and engine_ready(con, engine))
    return jsonify(enabled=live, daily=daily)


@bp.get('/api/photo-search/identify/config')
@require_role('trader')
def identify_config():
    with db() as con:
        on, _ = _settings(con)
    return jsonify(enabled=bool(on and ps.ready()))


@bp.post('/api/photo-search')
@require_login
def search_by_photo():
    if too_many_requests('photo-search', 30, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    file = request.files.get('image')
    if not file:
        return jsonify(error='Choose or take a photo first.'), 400
    try:
        image = _prepare_image(file)                         # a real picture, upright, small (also strips hidden data)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    user = g.user['id']
    with db() as con:
        on, daily = _settings(con)
        engine, min_similarity = engine_settings(con)
        if not on or not engine_ready(con, engine):
            return jsonify(error='Photo search is coming soon.'), 403
        if not ps.take(con, user, daily):
            return jsonify(error=f'You have used your {daily} photo searches for today. Try again tomorrow, or type what you are looking for.'), 429
        categories = [c['name'] for c in list_categories(con, used_only=True)] if engine == 'vision' else []
    try:
        if engine == 'vision':
            return jsonify(result=ps.identify(image, 'image/jpeg', categories))
        vector = vs.embed(engine, image)
        with db() as con:
            found = vs.similar_ids(con, engine, vector, min_similarity)
            products = _products_by_id(con, [pid for pid, _ in found])
        sim = dict(found)
        for item in products:
            item['similarity'] = round(sim[item['id']], 3)
        return jsonify(result={'mode': 'visual', 'products': products})
    except Exception as error:      # noqa: BLE001  the provider's fault never costs a search
        current_app.logger.warning('Photo search failed: %s', error)
        with db() as con:
            ps.give_back(con, user)
        return jsonify(error='We could not look at that photo. Please try again.'), 502


def _products_by_id(con, ids):
    """Product cards for these ids in the same order, only what this shopper may see (country rules, in stock)."""
    if not ids:
        return []
    import countries
    from helpers import public_product_dict
    from routes.shop import PRODUCT_SELECT
    rows = {r['id']: r for r in con.execute(countries.scoped(PRODUCT_SELECT) + ' AND p.stock > 0 AND p.id = ANY(%s)', (ids,)).fetchall()}
    return [public_product_dict(rows[i]) for i in ids if i in rows]


@bp.post('/api/photo-search/identify')
@require_role('trader')
def identify_for_product():
    """A trader's helper in the product editor: name + category from the main photo. Every category is offered (a trader may use any)."""
    if too_many_requests('product-identify', 60, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    file = request.files.get('image')
    try:
        if file:
            image = _prepare_image(file)
        else:                                   # a photo that is already saved: fetched here, because the browser may not call Cloudinary itself
            image = _prepare_image(io.BytesIO(_saved_photo(request.form.get('image_url', ''))))
    except ValueError as error:
        return jsonify(error=str(error)), 400
    user = g.user['id']
    with db() as con:
        on = con.execute('SELECT photo_search, product_identify_daily FROM ai_image_settings WHERE id=1').fetchone()
        if not on or not on['photo_search'] or not ps.ready():
            return jsonify(error='Identify with AI is coming soon.'), 403
        daily = int(on['product_identify_daily'])
        if not ps.take(con, user, daily, 'product'):
            return jsonify(error=f'You have used your {daily} AI identifications for today. Type the name and category yourself, or try again tomorrow.'), 429
        categories = [c['name'] for c in list_categories(con)]
    try:
        result = ps.identify(image, 'image/jpeg', categories)
    except Exception as error:      # noqa: BLE001
        current_app.logger.warning('Product identify failed: %s', error)
        with db() as con:
            ps.give_back(con, user, 'product')
        return jsonify(error='We could not look at that photo. Please try again.'), 502
    return jsonify(result={'is_product': result['is_product'], 'name': result['name'], 'category': result['category']})
