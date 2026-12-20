"""Shared pieces for every map provider: errors, safe HTTP calls, coordinate checks and the standard address shape."""
import contextlib
import contextvars
import logging
import math

import requests

import config

log = logging.getLogger('shipping.maps')
TIMEOUT = 8

# (min lat, max lat, min lng, max lng): a loose box, only to reject pins in the wrong part of the world
COUNTRY_BOXES = {
    'ng': (3.8, 14.0, 2.5, 15.0), 'gh': (4.5, 11.5, -3.5, 1.5), 'ke': (-5.0, 5.5, 33.5, 42.0), 'za': (-35.0, -22.0, 16.0, 33.0), 'bj': (6.0, 12.5, 0.7, 3.9),
    'tg': (6.0, 11.2, -0.2, 1.9), 'ci': (4.2, 10.8, -8.7, -2.4), 'sn': (12.2, 16.8, -17.7, -11.3), 'cm': (1.6, 13.2, 8.4, 16.3), 'ug': (-1.6, 4.3, 29.5, 35.1),
    'tz': (-11.8, -0.9, 29.2, 40.6), 'rw': (-2.9, -1.0, 28.8, 30.95), 'et': (3.3, 15.0, 32.9, 48.1), 'zm': (-18.2, -8.1, 21.9, 33.8), 'zw': (-22.5, -15.5, 25.2, 33.1),
    'bw': (-27.0, -17.7, 19.9, 29.4), 'eg': (21.9, 31.8, 24.6, 36.0), 'ma': (27.5, 36.0, -13.3, -0.9), 'gb': (49.8, 60.9, -8.7, 1.9), 'ie': (51.3, 55.5, -10.7, -5.9),
    'fr': (41.0, 51.2, -5.5, 9.8), 'de': (47.2, 55.1, 5.8, 15.1), 'us': (24.3, 49.5, -125.0, -66.5), 'ca': (41.6, 83.2, -141.0, -52.5), 'in': (6.5, 35.7, 68.0, 97.5),
    'ae': (22.4, 26.2, 51.5, 56.5)}
_scope = contextvars.ContextVar('maps_country', default=None)


def country():
    """The country map searches are limited to right now: the one set for this request, else the server's default (DELIVERY_COUNTRY)."""
    return _scope.get() or config.DELIVERY_COUNTRY


@contextlib.contextmanager
def country_scope(code):
    token = _scope.set(str(code or '').lower()[:2] or None)
    try:
        yield
    finally:
        _scope.reset(token)


def set_country(code):
    return _scope.set(str(code or '').lower()[:2] or None)


def reset_country(token):
    _scope.reset(token)


class MapsError(Exception):
    """A maps lookup failed in a way the person should be told about."""
    def __init__(self, message, status=502):
        super().__init__(message)
        self.message, self.status = message, status


def valid_coordinates(lat, lng, country_code=None):
    """True for real, finite coordinates inside that country's rough box. With no country given it uses the one set for this request
    (else the server default, Nigeria)."""
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(lat) and math.isfinite(lng)) or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return False
    code = str(country_code or _scope.get() or config.DELIVERY_COUNTRY or '').lower()
    box = None if code == '*' else COUNTRY_BOXES.get(code)       # '*' = already checked against its own country: only make sure it is a real point
    return True if not box else box[0] <= lat <= box[1] and box[2] <= lng <= box[3]


def http_json(method, url, **kwargs):
    """One outgoing call with a timeout. Keys are never written to the log (only the status and a short body)."""
    try:
        response = requests.request(method, url, timeout=TIMEOUT, **kwargs)
    except requests.RequestException as error:
        log.warning('maps request failed: %s', error.__class__.__name__)
        raise MapsError('The map service did not answer. Please try again.') from error
    if response.status_code >= 400:
        log.warning('maps http %s: %s', response.status_code, response.text[:200])
        raise MapsError('The map service refused the request. Please try again later.')
    try:
        return response.json()
    except ValueError as error:
        raise MapsError('The map service sent an unreadable answer.') from error


def blank_location(lat, lng):
    return {'address': '', 'area': '', 'city': '', 'state': '', 'country': country(), 'landmark': '',
            'latitude': float(lat), 'longitude': float(lng), 'place_id': '', 'formatted': ''}


def encode_point(lat, lng):
    """Providers without stable place ids: a chosen suggestion is remembered as its coordinates."""
    return f'{float(lat):.6f},{float(lng):.6f}'


def decode_point(text):
    try:
        lat, lng = (float(x) for x in str(text).split(',', 1))
    except ValueError:
        raise MapsError('That place could not be found.', 404)
    if not valid_coordinates(lat, lng):
        raise MapsError('That place is outside the area we deliver to.', 400)
    return lat, lng
