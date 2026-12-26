"""Search by photo (see photo_search_service for the rules)."""
from flask import Blueprint, current_app, g, jsonify, request

import photo_search_service as ps
from auth import require_login
from categories import list_categories
from database import db
from helpers import TOO_MANY_MESSAGE, too_many_requests
from routes.ai_image import _prepare_image

bp = Blueprint('photo_search', __name__)


def _settings(con):
    row = con.execute('SELECT photo_search, photo_search_daily FROM ai_image_settings WHERE id=1').fetchone()
    return (bool(row['photo_search']), int(row['photo_search_daily'])) if row else (False, 15)


@bp.get('/api/photo-search/config')
def config():
    with db() as con:
        on, daily = _settings(con)
    return jsonify(enabled=bool(on and ps.ready()), daily=daily)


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
        if not on or not ps.ready():
            return jsonify(error='Photo search is coming soon.'), 403
        if not ps.take(con, user, daily):
            return jsonify(error=f'You have used your {daily} photo searches for today. Try again tomorrow, or type what you are looking for.'), 429
        categories = [c['name'] for c in list_categories(con, used_only=True)]   # only where something is for sale
    try:
        result = ps.identify(image, 'image/jpeg', categories)
    except Exception as error:      # noqa: BLE001  the provider's fault never costs a search
        current_app.logger.warning('Photo search failed: %s', error)
        with db() as con:
            ps.give_back(con, user)
        return jsonify(error='We could not look at that photo. Please try again.'), 502
    return jsonify(result=result)
