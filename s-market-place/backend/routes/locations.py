"""Location tools: map config, address search, GPS reverse lookup, and the trader's collection address."""
import logging

from flask import Blueprint, g, jsonify, request

import config
from auth import require_login, require_role
from database import db
import countries
from shipping import maps_common, maps_service
from shipping.audit import audit
from shipping.location_rules import clean_location
from helpers import TOO_MANY_MESSAGE, json_body, too_many_requests

bp = Blueprint('locations', __name__)
log = logging.getLogger('shipping.locations')


@bp.before_request
def _limit_maps_to_country():
    """Searches and pins are limited to ONE country per request: the one the page asks for (?country=gh), else the server default."""
    code = str(request.args.get('country') or '').strip().lower()
    g._maps_token = maps_common.set_country(code if code and code in countries.CATALOGUE else None)


@bp.teardown_request
def _release_maps_country(_error):
    token = g.pop('_maps_token', None)
    if token is not None:
        try:
            maps_common.reset_country(token)
        except ValueError:
            pass


def _maps(fn, *args):
    try:
        return fn(*args), None
    except maps_service.MapsError as error:
        return None, (jsonify(error=error.message), error.status)


@bp.get('/api/locations/config')
def maps_config():
    """What the page needs to show the map. Only the public browser key is ever included."""
    return jsonify(maps_service.map_config())


@bp.get('/api/locations/search')
@require_login
def search():
    text = request.args.get('q', '').strip()
    if len(text) < 3:
        return jsonify(suggestions=[])
    if too_many_requests('loc-search', 120, 600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    result, failure = _maps(maps_service.autocomplete, text[:150], request.args.get('token', '')[:64])
    return failure or jsonify(suggestions=result)


@bp.get('/api/locations/place')
@require_login
def place():
    place_id = request.args.get('place_id', '').strip()[:300]
    if not place_id:
        return jsonify(error='Choose a suggestion.'), 400
    if too_many_requests('loc-place', 60, 600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    result, failure = _maps(maps_service.place_details, place_id)
    if failure:
        return failure
    if not maps_service.valid_coordinates(result['latitude'], result['longitude']):
        return jsonify(error='That place is outside the area we deliver to.'), 400
    return jsonify(location={**result, 'geo_source': 'search'})


@bp.get('/api/locations/reverse')
@require_login
def reverse():
    try:
        lat, lng = float(request.args.get('lat', '')), float(request.args.get('lng', ''))
    except ValueError:
        return jsonify(error='Invalid position.'), 400
    if not maps_service.valid_coordinates(lat, lng):
        return jsonify(error='This position is outside the area we deliver to.'), 400
    if too_many_requests('loc-reverse', 90, 600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    result, failure = _maps(maps_service.reverse_geocode, lat, lng)
    return failure or jsonify(location={**result, 'geo_source': request.args.get('source') if request.args.get('source') in ('gps', 'pin') else 'pin'})


@bp.post('/api/locations/geocode')
@require_login
def geocode():
    """A hand-typed address -> coordinates where Google can find them (the person can still adjust the pin)."""
    parts = [str(json_body().get(k, '')).strip() for k in ('address', 'area', 'city', 'state')]
    text = ', '.join(p for p in parts if p)[:300]
    if len(text) < 6:
        return jsonify(error='Type a fuller address first.'), 400
    if too_many_requests('loc-geocode', 40, 600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    result, failure = _maps(maps_service.geocode_text, text)
    if failure:
        return failure
    if not result or not maps_service.valid_coordinates(result['latitude'], result['longitude']):
        return jsonify(error='We could not find that address on the map. Move the pin to it by hand.'), 404
    return jsonify(location={**result, 'geo_source': 'search'})


# ----------------------------------------------------------------------------- trader collection address
PICKUP_COLUMNS = 'contact_name, contact_phone, address, area, city, state, country, landmark, pickup_notes, latitude, longitude, place_id, geo_source, updated_at'


@bp.get('/api/trader/pickup-address')
@require_role('trader')
def get_pickup():
    with db() as con:
        row = con.execute(f'SELECT {PICKUP_COLUMNS} FROM trader_pickup_addresses WHERE trader_id=%s', (g.user['id'],)).fetchone()
    return jsonify(pickup=None if not row else {**dict(row), 'updated_at': row['updated_at'].isoformat()})


@bp.put('/api/trader/pickup-address')
@require_role('trader')
def save_pickup():
    """The place a courier collects this trader's parcels. Real coordinates are required."""
    data = json_body()
    clean, error = clean_location(data, require_coords=True)
    if error:
        return jsonify(error=error), 400
    name, phone = str(data.get('contact_name', '')).strip(), str(data.get('contact_phone', '')).strip()
    notes = str(data.get('pickup_notes', '')).strip()
    if not (2 <= len(name) <= 120) or not (6 <= len(phone) <= 30) or len(notes) > 300:
        return jsonify(error='Add a contact name and phone number for the courier (notes up to 300 characters).'), 400
    with db() as con:
        before = con.execute('SELECT latitude, longitude, address FROM trader_pickup_addresses WHERE trader_id=%s', (g.user['id'],)).fetchone()
        con.execute(
            """INSERT INTO trader_pickup_addresses(trader_id, contact_name, contact_phone, address, area, city, state, country, landmark, pickup_notes,
                                                  latitude, longitude, place_id, geo_source, updated_at)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())
               ON CONFLICT (trader_id) DO UPDATE SET contact_name=EXCLUDED.contact_name, contact_phone=EXCLUDED.contact_phone, address=EXCLUDED.address,
                 area=EXCLUDED.area, city=EXCLUDED.city, state=EXCLUDED.state, country=EXCLUDED.country, landmark=EXCLUDED.landmark,
                 pickup_notes=EXCLUDED.pickup_notes, latitude=EXCLUDED.latitude, longitude=EXCLUDED.longitude, place_id=EXCLUDED.place_id,
                 geo_source=EXCLUDED.geo_source, updated_at=NOW()""",
            (g.user['id'], name, phone, clean['address'], clean['area'], clean['city'], clean['state'], clean['country'], clean['landmark'], notes,
             clean['latitude'], clean['longitude'], clean['place_id'], clean['geo_source']))
        audit(con, g.user['id'], 'pickup_address_saved', f"trader:{g.user['id']}",
              {'from': dict(before) if before else None, 'to': {'address': clean['address'], 'latitude': clean['latitude'], 'longitude': clean['longitude']}})
        from routes.shipping_admin import maybe_default_dynamic          # Stech Mart delivery is the default where it is on
        maybe_default_dynamic(con, g.user['id'])
    return jsonify(message='Collection address saved.')
