"""Builds the delivery part of a checkout: one shipment per trader, one combined total for the buyer.

quote_groups() only calculates (nothing is saved). save_shipments() stores the result as immutable rows once an order exists.

`groups` is {trader_id: {'lines': [ShipLine...], 'items': [{'product_id','name','quantity','unit_price_kobo'}], 'items_value_kobo': int,
                          'flat_fee_kobo': int}}  (flat_fee_kobo is the trader's existing per-product fee, used for flat-mode traders)
`dropoff` is {'name','phone','address','area','city','state','latitude','longitude'}."""
import json

import platform_settings
from shipping import pricing, sponsorship
from shipping.maps_common import MapsError, valid_coordinates
from shipping.routing import route_distance
from shipping.planning import plan_route
from shipping.pricing import DeliveryUnavailable

PICKUP_FIELDS = 'contact_name, contact_phone, address, area, city, state, landmark, pickup_notes, latitude, longitude'


def _pickup(con, trader_id):
    row = con.execute(f'SELECT {PICKUP_FIELDS} FROM trader_pickup_addresses WHERE trader_id=%s', (trader_id,)).fetchone()
    if not row:
        shop = con.execute('SELECT store_name FROM users WHERE id=%s', (trader_id,)).fetchone()
        raise DeliveryUnavailable(f"{(shop or {}).get('store_name') or 'A seller in your cart'} has not set a collection address yet, so delivery cannot be priced.", 422)
    pick = dict(row)
    pick['latitude'], pick['longitude'] = float(pick['latitude']), float(pick['longitude'])
    return pick


def _own_priced_shipment(con, base, group, kinds, pickup, dropoff):
    """The seller's own price: the highest flat fee, or their price per km x the route distance, whichever is higher (one charge per shop)."""
    flat = max([k['fee_kobo'] for k in kinds if k['kind'] == 'flat'] or [0])
    per_km = max([k['per_km_kobo'] for k in kinds if k['kind'] == 'per_km'] or [0])
    meters, method, km = 0, '', 0
    if per_km:
        try:
            meters, method = route_distance(con, (pickup['latitude'], pickup['longitude']), (float(dropoff['latitude']), float(dropoff['longitude'])))
        except MapsError as error:
            raise DeliveryUnavailable(str(error), 503)
        km = max(1, -(-meters // 1000))
    by_km = per_km * km
    fee = max(flat, by_km)
    label = f'Seller delivery ({km} km x your price per km)' if by_km > flat else 'Seller delivery fee'
    return {**base, 'pricing_mode': 'flat', 'engine': 'own-km' if by_km > flat else 'flat', 'pickup': pickup, 'dropoff': dropoff, 'packages': [], 'actual_g': 0,
            'volumetric_g': 0, 'chargeable_g': 0, 'distance_m': meters, 'distance_method': method, 'rates_id': None, 'full_fee_kobo': fee,
            'sponsor_trader_kobo': 0, 'sponsor_platform_kobo': 0, 'buyer_fee_kobo': fee, 'promo_id': None, 'promo_name': '', 'free_items_kobo': 0,
            'breakdown': [{'label': label, 'kobo': fee}] if fee else []}


def quote_groups(con, groups, dropoff):
    shipments, reserved = [], {}
    flags = {}
    for trader_id in sorted(groups):
        group = groups[trader_id]
        seller = con.execute('SELECT delivery_mode, country FROM users WHERE id=%s', (trader_id,)).fetchone()
        country = seller['country'] or 'ng'
        flag = flags.setdefault(country, platform_settings.delivery_flags(con, country))     # each country has its own switches and its own rates
        base = {'trader_id': trader_id, 'items': group['items'], 'items_value_kobo': group['items_value_kobo']}
        if seller['delivery_mode'] == 'dynamic' and flag['dynamic'] and group['lines']:      # deal-only baskets have no weight and keep today's behaviour (no fee)
            if not valid_coordinates(dropoff.get('latitude'), dropoff.get('longitude'), '*'):
                raise DeliveryUnavailable('Choose your exact delivery location (search, GPS or the map pin) so we can price delivery.', 422)
            pickup = _pickup(con, trader_id)
            kinds = group.get('paid_kinds') or []
            if kinds and all(k['kind'] in ('flat', 'per_km') for k in kinds):
                # Every paid item in this basket is priced by the SELLER (a flat fee and/or their own price per km): the seller delivers and keeps the fee.
                shipments.append(_own_priced_shipment(con, base, group, kinds, pickup, dropoff))
                continue
            q = pricing.quote_shipment(con, trader_id, group['lines'], (pickup['latitude'], pickup['longitude']),
                                       (float(dropoff['latitude']), float(dropoff['longitude'])), country)
            # Items the seller marked "free delivery" ship in the same parcel but the buyer is never charged for them:
            # the buyer's fee is what the PAID items alone would cost, and the seller covers the extra the free items add.
            paid_lines = [l for l in group['lines'] if getattr(l, 'paid_delivery', True)]
            free_extra = 0
            fee_for_buyer = q['fee_kobo']
            if len(paid_lines) != len(group['lines']):
                fee_for_buyer = 0
                if paid_lines:
                    pq = pricing.quote_shipment(con, trader_id, paid_lines, (pickup['latitude'], pickup['longitude']),
                                                (float(dropoff['latitude']), float(dropoff['longitude'])), country)
                    fee_for_buyer = min(pq['fee_kobo'], q['fee_kobo'])
                free_extra = q['fee_kobo'] - fee_for_buyer
            if not flag['platform']:
                # Dynamic price, but the trader delivers: the buyer pays the engine's price and it is the trader's own delivery income, exactly like a flat fee.
                shipments.append({**base, 'pricing_mode': 'flat', 'engine': 'dynamic-self', 'pickup': pickup, 'dropoff': dropoff, 'packages': q['packages'],
                                  'actual_g': q['actual_g'], 'volumetric_g': q['volumetric_g'], 'chargeable_g': q['chargeable_g'], 'distance_m': q['distance_m'],
                                  'distance_method': q['distance_method'], 'rates_id': q['rates_id'], 'full_fee_kobo': fee_for_buyer, 'sponsor_trader_kobo': 0,
                                  'sponsor_platform_kobo': 0, 'buyer_fee_kobo': fee_for_buyer, 'promo_id': None, 'promo_name': '', 'breakdown': q['breakdown'],
                                  'free_items_kobo': 0})
                continue
            spons = sponsorship.compute(con, trader_id, fee_for_buyer, group['items_value_kobo'], reserved)
            spons['trader_kobo'] += free_extra
            shipments.append({**base, 'pricing_mode': 'dynamic', 'engine': q['engine'], 'pickup': pickup, 'dropoff': dropoff,
                              'packages': q['packages'], 'actual_g': q['actual_g'], 'volumetric_g': q['volumetric_g'], 'chargeable_g': q['chargeable_g'],
                              'distance_m': q['distance_m'], 'distance_method': q['distance_method'], 'rates_id': q['rates_id'],
                              'full_fee_kobo': q['fee_kobo'], 'sponsor_trader_kobo': spons['trader_kobo'],
                              'sponsor_platform_kobo': spons['platform_kobo'], 'buyer_fee_kobo': spons['buyer_kobo'],
                              'promo_id': spons['promo_id'], 'promo_name': spons['promo_name'], 'breakdown': q['breakdown'],
                              'free_items_kobo': free_extra})
        else:
            fee = int(group.get('flat_fee_kobo') or 0)
            shipments.append({**base, 'pricing_mode': 'flat', 'engine': 'flat', 'pickup': {}, 'dropoff': dropoff, 'packages': [], 'actual_g': 0,
                              'volumetric_g': 0, 'chargeable_g': 0, 'distance_m': 0, 'distance_method': '', 'rates_id': None,
                              'full_fee_kobo': fee, 'sponsor_trader_kobo': 0, 'sponsor_platform_kobo': 0, 'buyer_fee_kobo': fee,
                              'promo_id': None, 'promo_name': '', 'breakdown': [{'label': 'Seller delivery fee', 'kobo': fee}] if fee else []})
    plan = None
    dynamic = [s for s in shipments if s['pricing_mode'] == 'dynamic']
    if len(dynamic) >= 1:
        plan = plan_route(con, [{'shipment_ref': s['trader_id'], 'trader_id': s['trader_id'], 'latitude': s['pickup']['latitude'],
                                 'longitude': s['pickup']['longitude'], 'address': s['pickup'].get('address', '')} for s in dynamic],
                          {'latitude': float(dropoff['latitude']), 'longitude': float(dropoff['longitude']), 'address': dropoff.get('address', '')})
        seq = {stop['trader_id']: stop['seq'] for stop in plan['stops'] if stop['type'] == 'pickup'}
        for s in dynamic:
            s['plan_seq'] = seq.get(s['trader_id'])
    return {'shipments': shipments,
            'delivery_total_kobo': sum(s['buyer_fee_kobo'] for s in shipments),
            'full_fee_total_kobo': sum(s['full_fee_kobo'] for s in shipments),
            'sponsored_total_kobo': sum(s['sponsor_trader_kobo'] + s['sponsor_platform_kobo'] for s in shipments),
            'plan': plan}


def save_shipments(con, order_id, buyer_id, quote, quote_id=None):
    """Store the quote as shipment rows (+ the route plan) for a new order. Spends promo budget atomically; raises DeliveryUnavailable if a
    promo ran out between quote and order (the caller then re-quotes)."""
    ids = {}
    for s in quote['shipments']:
        if s['sponsor_platform_kobo'] and s['promo_id']:
            ok = con.execute("""UPDATE delivery_promos SET spent_kobo = spent_kobo + %s WHERE id=%s AND is_active AND ends_at > NOW()
                                AND (budget_kobo IS NULL OR spent_kobo + %s <= budget_kobo) RETURNING id""",
                             (s['sponsor_platform_kobo'], s['promo_id'], s['sponsor_platform_kobo'])).fetchone()
            if not ok:
                raise DeliveryUnavailable('A delivery discount just ended. Please review the new delivery price.', 409)
        row = con.execute(
            """INSERT INTO shipments(order_id, quote_id, trader_id, buyer_id, pricing_mode, engine, pickup, dropoff, items, packages, actual_g, volumetric_g,
                   chargeable_g, distance_m, distance_method, rates_id, full_fee_kobo, sponsor_trader_kobo, sponsor_platform_kobo, buyer_fee_kobo, promo_id,
                   breakdown, plan_seq)
               VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s) RETURNING id""",
            (order_id, quote_id, s['trader_id'], buyer_id, s['pricing_mode'], s['engine'], json.dumps(s['pickup']), json.dumps(s['dropoff'], default=str),
             json.dumps(s['items']), json.dumps(s['packages']), s['actual_g'], s['volumetric_g'], s['chargeable_g'], s['distance_m'], s['distance_method'],
             s['rates_id'], s['full_fee_kobo'], s['sponsor_trader_kobo'], s['sponsor_platform_kobo'], s['buyer_fee_kobo'], s['promo_id'],
             json.dumps(s['breakdown']), s.get('plan_seq'))).fetchone()
        ids[s['trader_id']] = row['id']
    if quote.get('plan'):
        plan = quote['plan']
        stops = [{**stop, 'shipment_id': ids.get(stop['trader_id'])} for stop in plan['stops']]
        con.execute('INSERT INTO delivery_plans(order_id, buyer_id, stops, legs, total_distance_m, method) VALUES(%s,%s,%s::jsonb,%s::jsonb,%s,%s)',
                    (order_id, buyer_id, json.dumps(stops), json.dumps(plan['legs']), plan['total_distance_m'], plan['method']))
    return ids
