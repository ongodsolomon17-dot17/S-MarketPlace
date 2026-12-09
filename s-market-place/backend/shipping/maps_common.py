"""Shared pieces for every map provider: errors, safe HTTP calls, coordinate checks and the standard address shape."""
import logging
import math

import requests

import config

log = logging.getLogger('shipping.maps')
TIMEOUT = 8

# (min lat, max lat, min lng, max lng): a loose box, only to reject pins in the wrong part of the world
COUNTRY_BOXES = {'ng': (3.8, 14.0, 2.5, 15.0), 'gh': (4.5, 11.5, -3.5, 1.5), 'ke': (-5.0, 5.5, 33.5, 42.0)}


class MapsError(Exception):
    """A maps lookup failed in a way the person should be told about."""
    def __init__(self, message, status=502):
        super().__init__(message)
        self.message, self.status = message, status


def valid_coordinates(lat, lng):
    """True for real, finite coordinates inside the delivery country's rough box (Nigeria by default)."""
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(lat) and math.isfinite(lng)) or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return False
    box = COUNTRY_BOXES.get(config.DELIVERY_COUNTRY)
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
    return {'address': '', 'area': '', 'city': '', 'state': '', 'country': config.DELIVERY_COUNTRY, 'landmark': '',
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
