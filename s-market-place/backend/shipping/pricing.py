"""Chooses the pricing engine from the SERVER setting DELIVERY_PRICING_ENGINE. The browser never picks one.

quote_shipment() returns the same standard structure whichever engine priced it:
{trader_id, engine, distance_m, distance_method, actual_g, volumetric_g, chargeable_g, packages, fee_kobo, breakdown}
If the platform engine fails the buyer gets a clear refusal; the local engine steps in only when
DELIVERY_LOCAL_FALLBACK=1 is set on purpose."""
import logging

import config
from shipping import engine_local, engine_platform
from shipping.maps_common import MapsError
from shipping.packaging import ShippingDataError, build_packages
from shipping.rates import RatesError, load_active_rates
from shipping.routing import route_distance

log = logging.getLogger('shipping.pricing')


class DeliveryUnavailable(Exception):
    """Safe-to-show reason delivery could not be priced; `status` is the HTTP code to use."""
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def active_engine_name():
    return 'platform' if config.DELIVERY_PRICING_ENGINE == 'platform' else 'local'


def quote_shipment(con, trader_id, lines, origin, destination, country='ng'):
    """lines: list[ShipLine]; origin/destination: (lat, lng). Raises DeliveryUnavailable on any problem."""
    try:
        rates = load_active_rates(con, country)
        pack = build_packages(lines, rates['volumetric_divisor'])
        meters, method = route_distance(con, origin, destination)
    except RatesError as error:
        raise DeliveryUnavailable(str(error), 503)
    except ShippingDataError as error:
        raise DeliveryUnavailable(str(error), 422)
    except MapsError as error:
        raise DeliveryUnavailable(str(error), getattr(error, 'status', 503) if getattr(error, 'status', 503) in (400, 404, 503) else 503)

    engine = active_engine_name()
    try:
        if engine == 'platform':
            try:
                priced = engine_platform.price(rates, meters, pack['chargeable_g'])
            except engine_platform.PlatformUnavailable:
                if not config.DELIVERY_LOCAL_FALLBACK:
                    raise DeliveryUnavailable('Delivery pricing is temporarily unavailable. Please try again shortly.', 503)
                log.warning('platform engine unavailable, using local fallback')
                engine = 'local'
                priced = engine_local.price(rates, meters, pack['chargeable_g'])
        else:
            priced = engine_local.price(rates, meters, pack['chargeable_g'])
    except engine_local.QuoteRefused as error:
        raise DeliveryUnavailable(str(error), 422)
    return {'trader_id': trader_id, 'engine': engine, 'distance_m': meters, 'distance_method': method,
            'actual_g': pack['actual_g'], 'volumetric_g': pack['volumetric_g'], 'chargeable_g': pack['chargeable_g'],
            'packages': pack['packages'], 'fee_kobo': priced['fee_kobo'], 'breakdown': priced['breakdown'],
            'rates_id': rates['id']}
