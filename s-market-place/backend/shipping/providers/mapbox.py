"""Mapbox provider (Geocoding v6; map tiles for the picker)."""
import config
from shipping import maps_common as _mc
from shipping.maps_common import MapsError, blank_location, decode_point, encode_point, http_json, valid_coordinates

NAME = 'mapbox'
BASE = 'https://api.mapbox.com'


def server_key():
    return config.MAPBOX_SERVER_TOKEN


def _params(**extra):
    return {'access_token': config.MAPBOX_SERVER_TOKEN, 'country': _mc.country(), **extra}


def _from_feature(f, lat=None, lng=None):
    p, ctx = f.get('properties', {}), f.get('properties', {}).get('context', {})
    coords = p.get('coordinates') or {}
    lat = coords.get('latitude') if lat is None else lat
    lng = coords.get('longitude') if lng is None else lng
    number = (ctx.get('address') or {}).get('address_number', '')
    street = (ctx.get('street') or {}).get('name', '') or (ctx.get('address') or {}).get('street_name', '')
    return {
        'address': (f'{number} {street}'.strip() or p.get('name', ''))[:300],
        'area': ((ctx.get('neighborhood') or {}).get('name') or (ctx.get('locality') or {}).get('name') or '')[:120],
        'city': ((ctx.get('place') or {}).get('name') or (ctx.get('district') or {}).get('name') or '')[:80],
        'state': (ctx.get('region') or {}).get('name', '')[:80],
        'country': ((ctx.get('country') or {}).get('country_code') or _mc.country()).lower()[:2],
        'landmark': p.get('name', '')[:160] if p.get('feature_type') == 'poi' else '',
        'latitude': float(lat), 'longitude': float(lng), 'place_id': '', 'formatted': p.get('full_address') or p.get('place_formatted', '')[:300],
    }


def autocomplete(text, token=''):
    data = http_json('GET', f'{BASE}/search/geocode/v6/forward', params=_params(q=text, limit=6, autocomplete='true'))
    out = []
    for f in data.get('features', []):
        c = f.get('properties', {}).get('coordinates') or {}
        if 'latitude' in c and valid_coordinates(c['latitude'], c['longitude']):
            out.append({'place_id': encode_point(c['latitude'], c['longitude']), 'text': f['properties'].get('full_address') or f['properties'].get('name', '')})
    return out[:6]


def reverse_geocode(lat, lng):
    data = http_json('GET', f'{BASE}/search/geocode/v6/reverse', params=_params(latitude=f'{float(lat):.6f}', longitude=f'{float(lng):.6f}', limit=1))
    features = data.get('features') or []
    return _from_feature(features[0], lat, lng) if features else blank_location(lat, lng)


def place_details(place_id):
    lat, lng = decode_point(place_id)
    return reverse_geocode(lat, lng)


def geocode_text(text):
    data = http_json('GET', f'{BASE}/search/geocode/v6/forward', params=_params(q=text, limit=1))
    features = data.get('features') or []
    return _from_feature(features[0]) if features and (features[0].get('properties', {}).get('coordinates')) else None


def browser_map():
    token = config.MAPBOX_BROWSER_TOKEN
    if not token:
        return {}
    return {'tiles_url': f'{BASE}/styles/v1/mapbox/streets-v12/tiles/256/{{z}}/{{x}}/{{y}}?access_token={token}', 'attribution': '© Mapbox © OpenStreetMap', 'max_zoom': 18}


def route_distance_m(origin, dest):
    data = http_json('GET', f'{BASE}/directions/v5/mapbox/driving/{origin[1]:.6f},{origin[0]:.6f};{dest[1]:.6f},{dest[0]:.6f}',
                     params={'overview': 'false', 'access_token': config.MAPBOX_SERVER_TOKEN})
    try:
        return int(round(data['routes'][0]['distance']))
    except (KeyError, IndexError, TypeError, ValueError):
        raise MapsError('No driving route was found between these places.', 404)
