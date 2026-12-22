"""Glue between the cart and the shipping engine: turns cart lines into per-trader groups, and stores / checks delivery quotes.

A quote is held in the database under a random id. It belongs to one buyer, one cart and one drop-off point, works once, and
expires after the admin's quote lifetime. At checkout the price is calculated AGAIN from the live data and must match the quote
the buyer saw; if not, the buyer is shown the new price instead of being charged a different one."""
import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from shipping.money import naira_to_kobo
from shipping.packaging import ShipLine
from shipping.pricing import DeliveryUnavailable
from shipping.maps_common import valid_coordinates

DEFAULT_TTL_MINUTES = 15


def shop_flat_fees(product_quantities, product_rows, offer_lines):
    """The existing flat rule: each shop charges the highest item fee once (an offer may carry its own fee)."""
    shop_fee = {}
    for product_id in product_quantities:
        row = product_rows[product_id]
        shop_fee[row['trader_id']] = max(shop_fee.get(row['trader_id'], Decimal('0')), row['delivery_fee'] if row['delivery_fee'] >= 1 else Decimal('0'))
    for offer, _quantity in offer_lines:
        row = product_rows[offer['product_id']]
        fee = row['delivery_fee'] if offer['delivery_fee'] is None else offer['delivery_fee']
        shop_fee[row['trader_id']] = max(shop_fee.get(row['trader_id'], Decimal('0')), fee)
    return shop_fee


def _own_price(row):
    """The seller's own way of charging for this product: {'kind':'flat','fee_kobo'}, {'kind':'per_km','per_km_kobo'}, or None (priced by the engine)."""
    kind = row.get('delivery_kind')
    if kind == 'flat' and row['delivery_fee'] >= 1:
        return {'kind': 'flat', 'fee_kobo': naira_to_kobo(row['delivery_fee'])}
    if kind == 'per_km' and row.get('delivery_per_km'):
        return {'kind': 'per_km', 'per_km_kobo': naira_to_kobo(row['delivery_per_km'])}
    return None


def groups_from_cart(con, product_lines, offer_lines, deal_lines, product_rows, shop_fee):
    """-> {trader_id: {'lines','items','items_value_kobo','flat_fee_kobo'}} ready for shipments.quote_groups()."""
    ids = sorted({row['id'] for row, _ in product_lines} | {o['product_id'] for o, _ in offer_lines})
    profiles = {r['id']: r for r in con.execute(
        'SELECT id, ship_weight_kg, ship_length_cm, ship_width_cm, ship_height_cm, units_per_package FROM products WHERE id = ANY(%s)', (ids,)).fetchall()}
    groups = {}

    def group(trader_id):
        return groups.setdefault(trader_id, {'lines': [], 'items': [], 'items_value_kobo': 0, 'flat_fee_kobo': naira_to_kobo(shop_fee.get(trader_id, 0))})

    def add_product(row, quantity, price, paid=True, own=None):
        prof = profiles[row['id']]
        dims = (prof['ship_length_cm'], prof['ship_width_cm'], prof['ship_height_cm'])
        entry = group(row['trader_id'])
        entry['lines'].append(ShipLine(row['id'], row['name'], quantity, prof['ship_weight_kg'], dims if all(d is not None for d in dims) else None,
                                       prof['units_per_package'] or 1, paid))
        if paid:                                          # how the seller chose to charge for this item: own price (flat / per km) or the engine's
            entry.setdefault('paid_kinds', []).append(own or {'kind': 'dynamic'})
        entry['items'].append({'product_id': row['id'], 'name': row['name'], 'quantity': quantity, 'unit_price_kobo': naira_to_kobo(price)})
        entry['items_value_kobo'] += naira_to_kobo(price) * quantity

    for row, quantity in product_lines:
        add_product(row, quantity, row['price'], row['delivery_fee'] > 0, _own_price(row))
    for offer, quantity in offer_lines:
        row = product_rows[offer['product_id']]
        offer_fee = row['delivery_fee'] if offer['delivery_fee'] is None else offer['delivery_fee']
        add_product(row, quantity, min(offer['amount'], row['price']), offer_fee > 0)
    for row, quantity in deal_lines:                      # deals have no shipping profile: listed, never priced (as before)
        entry = group(row['trader_id'])
        entry['items'].append({'deal_id': row['id'], 'name': row['title'], 'quantity': quantity, 'unit_price_kobo': naira_to_kobo(row['price'])})
        entry['items_value_kobo'] += naira_to_kobo(row['price']) * quantity
    return groups


def fingerprint(cart_key, dropoff):
    """Same cart + same drop-off point -> same fingerprint. `cart_key` is built from the merged product/offer/deal quantities."""
    point = [round(float(dropoff['latitude']), 5), round(float(dropoff['longitude']), 5)] if valid_coordinates(dropoff.get('latitude'), dropoff.get('longitude'), '*') else None
    return hashlib.sha256(json.dumps([cart_key, point], sort_keys=True).encode()).hexdigest()


def create_quote(con, buyer_id, fp, quote):
    row = con.execute('SELECT MIN(quote_ttl_minutes) AS quote_ttl_minutes FROM delivery_rate_config WHERE is_active').fetchone()
    minutes = (row and row['quote_ttl_minutes']) or DEFAULT_TTL_MINUTES
    quote_id = 'Q' + secrets.token_urlsafe(24)
    expires = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    con.execute('INSERT INTO delivery_quotes(id, buyer_id, fingerprint, payload, delivery_total_kobo, expires_at) VALUES(%s,%s,%s,%s::jsonb,%s,%s)',
                (quote_id, buyer_id, fp, json.dumps(quote, default=str), quote['delivery_total_kobo'], expires))
    return quote_id, expires


def load_quote(con, quote_id, buyer_id, fp):
    """Locks and returns the stored quote row, or raises DeliveryUnavailable(409) with a message the buyer can act on."""
    row = con.execute('SELECT * FROM delivery_quotes WHERE id=%s AND buyer_id=%s FOR UPDATE', (str(quote_id)[:60], buyer_id)).fetchone()
    if not row:
        raise DeliveryUnavailable('Your delivery price could not be found. Please review your delivery details again.', 409)
    if row['order_id'] is not None:
        raise DeliveryUnavailable('That delivery price was already used. Please review your delivery details again.', 409)
    if row['expires_at'] <= datetime.now(timezone.utc):
        raise DeliveryUnavailable('Your delivery price expired. Please review the new price.', 409)
    if row['fingerprint'] != fp:
        raise DeliveryUnavailable('Your cart or delivery location changed. Please review the new delivery price.', 409)
    return row


def buyer_view(con, quote):
    """The itemised breakdown the BUYER sees (no pickup addresses, no courier costs, no sponsor sources)."""
    shops = {r['id']: r['store_name'] or r['username'] for r in con.execute(
        'SELECT id, store_name, username FROM users WHERE id = ANY(%s)', ([s['trader_id'] for s in quote['shipments']],)).fetchall()}
    naira = lambda k: float(Decimal(int(k)) / 100)
    shipments = []
    for s in quote['shipments']:
        shipments.append({'trader_id': s['trader_id'], 'shop': shops.get(s['trader_id'], 'Seller'), 'mode': s['pricing_mode'],
                          'items': [{'name': i['name'], 'quantity': i['quantity']} for i in s['items']],
                          'distance_km': round(s['distance_m'] / 1000, 1), 'weight_kg': s['chargeable_g'] / 1000,
                          'delivery_fee': naira(s['full_fee_kobo'] - s.get('free_items_kobo', 0)),
                          'discount': naira(s['sponsor_trader_kobo'] + s['sponsor_platform_kobo'] - s.get('free_items_kobo', 0)),
                          'you_pay': naira(s['buyer_fee_kobo']),
                          'breakdown': [{'label': b['label'], 'amount': naira(b['kobo'])} for b in s['breakdown']]})
    return {'shipments': shipments, 'delivery_total': naira(quote['delivery_total_kobo']), 'full_fee_total': naira(quote['full_fee_total_kobo']),
            'discount_total': naira(quote['sponsored_total_kobo'])}
