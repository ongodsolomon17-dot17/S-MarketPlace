"""Combined delivery planning for ONE order that has parcels from several traders.

The courier collects every parcel, then delivers once. Order: start at the pickup farthest from the buyer and keep moving to the
nearest unvisited pickup, so the route ends close to the buyer. Legs use road distance when the map provider is available.
This plan is operational information (and lets the admin compare the real combined trip with what was charged); each
shipment's fee is still priced on its own trader-to-buyer distance."""
import config
from shipping.maps_common import MapsError
from shipping.routing import haversine_m, route_distance


def plan_route(con, pickups, dropoff):
    """pickups: [{'shipment_ref', 'trader_id', 'latitude', 'longitude', 'address'}]; dropoff: {'latitude','longitude','address'}."""
    if not pickups:
        return {'stops': [], 'legs': [], 'total_distance_m': 0, 'method': 'none'}
    dest = (dropoff['latitude'], dropoff['longitude'])
    left = list(pickups)
    first = max(left, key=lambda p: haversine_m((p['latitude'], p['longitude']), dest))
    order = [first]; left.remove(first)
    while left:
        here = (order[-1]['latitude'], order[-1]['longitude'])
        nxt = min(left, key=lambda p: haversine_m(here, (p['latitude'], p['longitude'])))
        order.append(nxt); left.remove(nxt)
    stops = [{'seq': i + 1, 'type': 'pickup', 'shipment_ref': p['shipment_ref'], 'trader_id': p['trader_id'],
              'latitude': p['latitude'], 'longitude': p['longitude'], 'address': p.get('address', '')} for i, p in enumerate(order)]
    stops.append({'seq': len(stops) + 1, 'type': 'dropoff', 'shipment_ref': None, 'trader_id': None,
                  'latitude': dest[0], 'longitude': dest[1], 'address': dropoff.get('address', '')})
    legs, total, methods = [], 0, set()
    for a, b in zip(stops, stops[1:]):
        try:
            meters, method = route_distance(con, (a['latitude'], a['longitude']), (b['latitude'], b['longitude']))
        except MapsError:
            meters, method = None, 'unavailable'
        legs.append({'from_seq': a['seq'], 'to_seq': b['seq'], 'distance_m': meters, 'method': method})
        methods.add(method)
        if meters is not None:
            total += meters
    known = all(leg['distance_m'] is not None for leg in legs)
    method = 'road' if methods == {'road'} else ('unavailable' if not known else 'mixed')
    return {'stops': stops, 'legs': legs, 'total_distance_m': total if known else None, 'method': method}
