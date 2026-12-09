"""Google Maps provider (Places API New + Geocoding API)."""
import config
from shipping.maps_common import MapsError, http_json

NAME = 'google'


def server_key():
    return config.GOOGLE_MAPS_SERVER_KEY


def _call(method, url, **kwargs):
    return http_json(method, url, **kwargs)


def _headers(mask):
    return {'X-Goog-Api-Key': config.GOOGLE_MAPS_SERVER_KEY, 'X-Goog-FieldMask': mask, 'Content-Type': 'application/json'}


def autocomplete(text, token=''):
    """Suggestions while someone types an address (Places API New)."""
    body = {'input': text, 'includedRegionCodes': [config.DELIVERY_COUNTRY]}
    if token:
        body['sessionToken'] = token
    data = _call('POST', 'https://places.googleapis.com/v1/places:autocomplete', json=body,
                    headers=_headers('suggestions.placePrediction.placeId,suggestions.placePrediction.text.text'))
    return [{'place_id': s['placePrediction']['placeId'], 'text': s['placePrediction']['text']['text']}
            for s in data.get('suggestions', []) if 'placePrediction' in s][:6]


def _component(components, *kinds):
    for c in components:
        if any(k in c.get('types', []) for k in kinds):
            return c.get('longText') or c.get('long_name') or ''
    return ''


def _clean_geocode(result):
    """One geocoder result -> our address shape."""
    comps = result.get('address_components', [])
    loc = result['geometry']['location']
    number = _component(comps, 'street_number')
    street = _component(comps, 'route')
    return {
        'address': (f'{number} {street}'.strip() or result.get('formatted_address', '').split(',')[0])[:300],
        'area': (_component(comps, 'sublocality', 'sublocality_level_1', 'neighborhood') or _component(comps, 'administrative_area_level_3'))[:120],
        'city': (_component(comps, 'locality', 'administrative_area_level_2') or _component(comps, 'administrative_area_level_1'))[:80],
        'state': _component(comps, 'administrative_area_level_1')[:80],
        'country': (next((c['short_name'] for c in comps if 'country' in c.get('types', [])), config.DELIVERY_COUNTRY) or config.DELIVERY_COUNTRY).lower()[:2],
        'landmark': (_component(comps, 'point_of_interest', 'establishment', 'premise'))[:160],
        'latitude': float(loc['lat']), 'longitude': float(loc['lng']),
        'place_id': result.get('place_id', '')[:300], 'formatted': result.get('formatted_address', '')[:300],
    }


def place_details(place_id):
    """Full address and coordinates for one chosen suggestion."""
    data = _call('GET', 'https://maps.googleapis.com/maps/api/geocode/json',
                    params={'place_id': place_id, 'key': config.GOOGLE_MAPS_SERVER_KEY})
    if data.get('status') != 'OK' or not data.get('results'):
        raise MapsError('That place could not be found.', 404)
    return _clean_geocode(data['results'][0])


def reverse_geocode(lat, lng):
    """Address and nearby landmark for a pin."""
    data = _call('GET', 'https://maps.googleapis.com/maps/api/geocode/json',
                    params={'latlng': f'{float(lat):.6f},{float(lng):.6f}', 'region': config.DELIVERY_COUNTRY, 'key': config.GOOGLE_MAPS_SERVER_KEY})
    if data.get('status') not in ('OK', 'ZERO_RESULTS'):
        raise MapsError('The address for this pin could not be found.')
    if not data.get('results'):
        return {'address': '', 'area': '', 'city': '', 'state': '', 'country': config.DELIVERY_COUNTRY, 'landmark': '',
                'latitude': float(lat), 'longitude': float(lng), 'place_id': '', 'formatted': ''}
    cleaned = _clean_geocode(data['results'][0])
    cleaned['latitude'], cleaned['longitude'] = float(lat), float(lng)       # keep exactly where the pin is
    return cleaned


def geocode_text(text):
    """Coordinates for an address typed by hand (best effort; may return None)."""
    data = _call('GET', 'https://maps.googleapis.com/maps/api/geocode/json',
                    params={'address': text, 'region': config.DELIVERY_COUNTRY, 'components': f'country:{config.DELIVERY_COUNTRY.upper()}', 'key': config.GOOGLE_MAPS_SERVER_KEY})
    if data.get('status') != 'OK' or not data.get('results'):
        return None
    return _clean_geocode(data['results'][0])


def browser_map():
    """What the page needs to draw the map (Google loads its own script)."""
    return {'google_browser_key': config.GOOGLE_MAPS_BROWSER_KEY} if config.GOOGLE_MAPS_BROWSER_KEY else {}


def route_distance_m(origin, dest):
    body = {'origin': {'location': {'latLng': {'latitude': origin[0], 'longitude': origin[1]}}},
            'destination': {'location': {'latLng': {'latitude': dest[0], 'longitude': dest[1]}}}, 'travelMode': 'DRIVE'}
    data = _call('POST', 'https://routes.googleapis.com/directions/v2:computeRoutes', json=body, headers=_headers('routes.distanceMeters'))
    try:
        return int(data['routes'][0]['distanceMeters'])
    except (KeyError, IndexError, TypeError, ValueError):
        raise MapsError('No driving route was found between these places.', 404)
