"""Road distance between two points, from whichever map provider is active (TomTom, Mapbox or Google).
Answers are cached because the same shop-to-neighbourhood trips repeat and every call costs quota."""
import math
import logging

import config
from shipping import maps_service
from shipping.maps_common import MapsError, valid_coordinates

log = logging.getLogger('shipping.routing')
CACHE_DAYS = 30


def haversine_m(a, b):
    r = 6371000.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dphi, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return int(2 * r * math.asin(math.sqrt(h)))


def route_distance(con, origin, dest):
    """Returns (meters, method) where method is 'road' or 'straight_line_estimate'. Raises MapsError if neither is allowed."""
    for point in (origin, dest):
        if not valid_coordinates(*point, '*'):
            raise MapsError('A delivery location is not valid.', 400)
    module = maps_service.provider()
    key = (round(origin[0], 4), round(origin[1], 4), round(dest[0], 4), round(dest[1], 4), module.NAME if module else 'none')
    if module:
        cached = con.execute(
            """SELECT meters FROM route_cache WHERE origin_lat=%s AND origin_lng=%s AND dest_lat=%s AND dest_lng=%s AND provider=%s
               AND created_at > NOW() - make_interval(days => %s)""", (*key, CACHE_DAYS)).fetchone()
        if cached:
            return cached['meters'], 'road'
        try:
            meters = int(module.route_distance_m(origin, dest))
            con.execute(
                """INSERT INTO route_cache(origin_lat, origin_lng, dest_lat, dest_lng, provider, meters) VALUES(%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (origin_lat, origin_lng, dest_lat, dest_lng, provider) DO UPDATE SET meters=EXCLUDED.meters, created_at=NOW()""", (*key, meters))
            return meters, 'road'
        except MapsError:
            if not config.DELIVERY_ALLOW_STRAIGHT_LINE:
                raise
            log.warning('road route unavailable, using straight-line estimate')
    elif not config.DELIVERY_ALLOW_STRAIGHT_LINE:
        raise MapsError('Delivery distance cannot be worked out right now. Please try again later.', 503)
    return int(haversine_m(origin, dest) * config.DELIVERY_STRAIGHT_LINE_FACTOR), 'straight_line_estimate'
