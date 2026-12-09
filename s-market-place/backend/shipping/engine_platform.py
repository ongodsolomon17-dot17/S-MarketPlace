"""Slot for a third-party delivery platform. Not connected yet: it always says so, and never guesses a price.
When a platform is chosen later, only this file needs a real implementation (same quote structure as engine_local)."""
import config

NAME = 'platform'


class PlatformUnavailable(Exception):
    pass


def configured():
    return bool(config.PLATFORM_PRICING_API_URL and config.PLATFORM_PRICING_API_KEY)


def price(rates, distance_m, chargeable_g):
    raise PlatformUnavailable('The delivery platform is not connected yet.')
