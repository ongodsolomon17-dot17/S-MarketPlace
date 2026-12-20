"""TomTom provider (Search API: typeahead, geocode, reverse geocode; map tiles for the picker)."""
import config
from shipping import maps_common as _mc
from shipping.maps_common import MapsError, blank_location, decode_point, encode_point, http_json, valid_coordinates

NAME = 'tomtom'
BASE = 'https://api.tomtom.com'


def server_key():
    return config.TOMTOM_API_KEY


def _params(**extra):
    return {'key': config.TOMTOM_API_KEY, **extra}


def _from_address(addr, lat, lng, landmark='', place_id=''):
    number, street = addr.get('streetNumber', ''), addr.get('streetName', '')
    freeform = addr.get('freeformAddress', '')
    return {
        'address': (f'{number} {street}'.strip() or freeform.split(',')[0])[:300],
        'area': (addr.get('municipalitySubdivision') or addr.get('localName') or '')[:120],
        'city': (addr.get('municipality') or addr.get('countrySecondarySubdivision') or addr.get('countrySubdivision') or '')[:80],
        'state': (addr.get('countrySubdivisionName') or addr.get('countrySubdivision') or '')[:80],
        'country': (addr.get('countryCode') or _mc.country()).lower()[:2],
        'landmark': landmark[:160], 'latitude': float(lat), 'longitude': float(lng), 'place_id': place_id[:300], 'formatted': freeform[:300],
    }


def autocomplete(text, token=''):
    data = http_json('GET', f'{BASE}/search/2/search/{_quote(text)}.json',
                     params=_params(countrySet=_mc.country().upper(), limit=6, typeahead='true', idxSet='Str,Addr,PAD,POI,Geo'))
    out = []
    for r in data.get('results', []):
        pos = r.get('position') or {}
        if 'lat' not in pos or not valid_coordinates(pos['lat'], pos['lon']):
            continue
        label = (r.get('poi') or {}).get('name')
        text_ = r.get('address', {}).get('freeformAddress', '')
        out.append({'place_id': encode_point(pos['lat'], pos['lon']), 'text': f'{label}, {text_}' if label else text_})
    return out[:6]


def _quote(text):
    from urllib.parse import quote
    return quote(text, safe='')


def _landmark(lat, lng):
    """Best effort: the closest named place within 300 m (a shop, school, church...). Never fails the lookup."""
    try:
        data = http_json('GET', f'{BASE}/search/2/nearbySearch/.json', params=_params(lat=f'{lat:.6f}', lon=f'{lng:.6f}', radius=300, limit=1))
        return (data.get('results') or [{}])[0].get('poi', {}).get('name', '')
    except MapsError:
        return ''


def reverse_geocode(lat, lng):
    data = http_json('GET', f'{BASE}/search/2/reverseGeocode/{float(lat):.6f},{float(lng):.6f}.json', params=_params(radius=150, returnSpeedLimit='false'))
    found = data.get('addresses') or []
    if not found:
        return blank_location(lat, lng)
    return _from_address(found[0].get('address', {}), lat, lng, _landmark(float(lat), float(lng)))


def place_details(place_id):
    lat, lng = decode_point(place_id)
    return reverse_geocode(lat, lng)


def geocode_text(text):
    data = http_json('GET', f'{BASE}/search/2/geocode/{_quote(text)}.json', params=_params(countrySet=_mc.country().upper(), limit=1))
    results = data.get('results') or []
    if not results or 'lat' not in (results[0].get('position') or {}):
        return None
    pos = results[0]['position']
    return _from_address(results[0].get('address', {}), pos['lat'], pos['lon'])


def browser_map():
    """Map tiles for the picker (drawn with Leaflet). The browser key is public: restrict it to your website in TomTom's dashboard."""
    key = config.TOMTOM_BROWSER_KEY
    if not key:
        return {}
    return {'tiles_url': f'{BASE}/map/1/tile/basic/main/{{z}}/{{x}}/{{y}}.png?key={key}&tileSize=256', 'attribution': '© TomTom', 'max_zoom': 18}


def route_distance_m(origin, dest):
    """Driving distance in metres (Routing API)."""
    data = http_json('GET', f'{BASE}/routing/1/calculateRoute/{origin[0]:.6f},{origin[1]:.6f}:{dest[0]:.6f},{dest[1]:.6f}/json',
                     params=_params(routeType='fastest', traffic='false', travelMode='car'))
    try:
        return int(data['routes'][0]['summary']['lengthInMeters'])
    except (KeyError, IndexError, TypeError, ValueError):
        raise MapsError('No driving route was found between these places.', 404)
