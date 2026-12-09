"""Maps front door. Which company answers is chosen on the server with MAPS_PROVIDER (tomtom, mapbox or google),
so switching is one Render variable and nothing in the page or the checkout changes. Keys never leave the server
except the browser map key, which is public by design and must be restricted to your website."""
import config
import requests  # noqa: F401  (kept importable here so tests can replace requests.request)
from shipping.maps_common import MapsError, valid_coordinates  # noqa: F401  (re-exported)
from shipping.providers import google, mapbox, tomtom

PROVIDERS = {'tomtom': tomtom, 'mapbox': mapbox, 'google': google}


def provider():
    """The active provider module, or None when no key is set for it."""
    name = config.MAPS_PROVIDER
    if name in PROVIDERS:
        return PROVIDERS[name] if PROVIDERS[name].server_key() else None
    for module in PROVIDERS.values():      # MAPS_PROVIDER not set: use the first provider that has a key
        if module.server_key():
            return module
    return None


def configured():
    return provider() is not None


def _active():
    module = provider()
    if module is None:
        raise MapsError('Address search is not switched on yet. You can still type your address by hand.', 503)
    return module


def autocomplete(text, token=''):
    return _active().autocomplete(text, token)


def place_details(place_id):
    return _active().place_details(place_id)


def reverse_geocode(lat, lng):
    return _active().reverse_geocode(lat, lng)


def geocode_text(text):
    return _active().geocode_text(text)


def map_config():
    """Public map settings for the page. Contains only the browser key, never a server key."""
    module = provider()
    base = {'maps_enabled': module is not None, 'provider': module.NAME if module else '', 'country': config.DELIVERY_COUNTRY}
    return {**base, **(module.browser_map() if module else {})}
