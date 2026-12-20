"""Delivery for a cart that crosses a border. One function prices the cart for BOTH the quote shown to the buyer and the checkout, so they can never disagree.

Per trader, in this order:
  * the trader chose to deliver themselves for that country -> their own flat fee (origin money), credited to them, shown as "ships from <country>";
  * otherwise Stech Mart delivers:
      - goods the trader flagged "already at my hub" (and a hub in the buyer's country, and that country's dynamic delivery on)
        -> local delivery from the hub to the buyer, priced by the BUYER'S country's distance engine, in the buyer's money;
      - everything else -> cargo from the trader's country, priced by the country admins' corridor card (weight based), with the delivery days.
Money for Stech Mart delivery is collected by the platform; a self-delivering trader's fee goes to the trader."""
from decimal import Decimal

import countries as cc
import platform_settings
from shipping import cartquote, pricing
from shipping.maps_common import valid_coordinates
from shipping.packaging import ShipLine
from shipping.pricing import DeliveryUnavailable
from shipping.rates import RatesError, load_active_rates

CARGO_EXTRA_HOLD_DAYS = 14          # escrow stays held until the corridor's slowest delivery day + this many days


class CargoError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.message, self.status = message, status


def price_cart(con, origin, buyer, pay_currency, product_lines, offer_lines, deal_lines, product_rows, dropoff):
    from routes import cross_border                       # the corridor card lives there (imported late: that module is a route module)
    o, d = cc.country_row(con, origin), cc.country_row(con, buyer)
    fx = cc.fx_rate(con, o['currency'], pay_currency)
    if fx is None:
        raise CargoError('Prices for that country are not ready yet.', 503)
    conv = lambda amount: cc.convert_minor(amount, o['currency'], pay_currency, fx[0], fx[1])
    trader_ids = {r['trader_id'] for r in product_rows.values()} | {r['trader_id'] for r, _ in deal_lines}
    corr = {r['trader_id']: r for r in con.execute("SELECT trader_id, self_delivery FROM cross_border_requests WHERE trader_id = ANY(%s) AND dest_country=%s AND status='approved'",
                                                   (list(trader_ids), buyer)).fetchall()}
    hubs = {r['trader_id']: r for r in con.execute('SELECT * FROM trader_hubs WHERE trader_id = ANY(%s) AND country=%s', (list(trader_ids), buyer)).fetchall()}
    at_hub = {r['product_id'] for r in con.execute('SELECT product_id FROM product_hub_stock WHERE country=%s AND product_id = ANY(%s)', (buyer, list(product_rows))).fetchall()}
    flags = platform_settings.delivery_flags(con, buyer)
    engine_ready = flags['dynamic']
    if engine_ready:
        try:
            load_active_rates(con, buyer)
        except RatesError:
            engine_ready = False
    profiles = {r['id']: r for r in con.execute('SELECT id, ship_weight_kg, ship_length_cm, ship_width_cm, ship_height_cm, units_per_package FROM products WHERE id = ANY(%s)', (list(product_rows),)).fetchall()}

    # every purchased line as (trader, product_id or None, name, qty, unit price in origin money, weight, delivery_fee)
    lines = []
    for row, q in product_lines:
        lines.append({'tid': row['trader_id'], 'pid': row['id'], 'name': row['name'], 'qty': q, 'price': row['price'], 'weight': profiles[row['id']]['ship_weight_kg']})
    for offer, q in offer_lines:
        row = product_rows[offer['product_id']]
        lines.append({'tid': row['trader_id'], 'pid': row['id'], 'name': row['name'], 'qty': q, 'price': min(offer['amount'], row['price']), 'weight': profiles[row['id']]['ship_weight_kg']})
    for row, q in deal_lines:
        lines.append({'tid': row['trader_id'], 'pid': None, 'name': row['title'], 'qty': q, 'price': row['price'], 'weight': None})

    parts, platform_fee, self_fees, cargo_pids, hub_total = [], 0, {}, set(), 0
    cargo_units, cargo_weight, cargo_items = 0, Decimal('0'), Decimal('0')
    flat = cartquote.shop_flat_fees({r['id']: q for r, q in product_lines}, product_rows, offer_lines)
    hub_cities = []
    for tid in sorted(trader_ids):
        mine = [l for l in lines if l['tid'] == tid]
        if corr.get(tid, {}).get('self_delivery'):
            fee = Decimal(str(flat.get(tid, 0)))
            if fee > 0:
                self_fees[tid] = fee
            continue
        hub = hubs.get(tid) if engine_ready else None
        hub_lines = [l for l in mine if hub and l['pid'] in at_hub and l['weight'] is not None]
        cargo_lines = [l for l in mine if l not in hub_lines]
        if hub_lines:
            if not valid_coordinates(dropoff.get('latitude'), dropoff.get('longitude'), buyer):
                raise DeliveryUnavailable('Choose your exact delivery location (search, GPS or the map pin) so we can price delivery from the local hub.', 422)
            ship = []
            for l in hub_lines:
                p = profiles[l['pid']]
                dims = (p['ship_length_cm'], p['ship_width_cm'], p['ship_height_cm'])
                ship.append(ShipLine(l['pid'], l['name'], l['qty'], p['ship_weight_kg'], dims if all(x is not None for x in dims) else None, p['units_per_package'] or 1, True))
            q = pricing.quote_shipment(con, tid, ship, (float(hub['latitude']), float(hub['longitude'])), (float(dropoff['latitude']), float(dropoff['longitude'])), buyer)
            minor = cc.to_minor(Decimal(q['fee_kobo']) / 100, pay_currency)
            hub_total += minor
            hub_cities.append(hub['city'])
        for l in cargo_lines:
            w = Decimal(str(l['weight'] if l['weight'] is not None else 0.5))
            cargo_units += l['qty']; cargo_weight += w * l['qty']; cargo_items += Decimal(str(l['price'])) * l['qty']
            if l['pid']:
                cargo_pids.add(l['pid'])
    cargo = None
    if cargo_units:
        cargo, why = cross_border.delivery_quote_minor(con, origin, buyer, cargo_units, cargo_weight, conv(cargo_items))
        if why:
            raise CargoError(why, 409)
        platform_fee += cargo['fee_minor']
        parts.append({'label': f"Cargo from {o['name']}", 'minor': cargo['fee_minor']})
    if hub_total:
        platform_fee += hub_total
        parts.append({'label': f"Local delivery from the hub in {', '.join(sorted(set(hub_cities)))}", 'minor': hub_total})
    self_minor = sum(conv(f) for f in self_fees.values())
    if self_minor:
        parts.append({'label': 'Delivery by the seller', 'minor': self_minor})
    if cargo_units:
        ships_from = o['name']
    elif hub_total:
        ships_from = f"a local hub in {', '.join(sorted(set(hub_cities)))}"
    else:
        ships_from = o['name']
    return {'platform_fee_minor': platform_fee, 'self_fees': self_fees, 'self_fee_minor': self_minor, 'delivery_minor': platform_fee + self_minor,
            'eta_min': cargo['eta_min'] if cargo else None, 'eta_max': cargo['eta_max'] if cargo else None, 'parts': parts, 'ships_from': ships_from,
            'cargo_pids': cargo_pids, 'currency': pay_currency, 'symbol': d['currency_symbol'], 'origin_currency': o['currency'], 'from_hub': bool(hub_total), 'cargo': bool(cargo_units)}
