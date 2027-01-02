"""Buying: checkout, paying with Paystack, and the buyer's order history."""
import json
import re
import secrets
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg
from flask import Blueprint, current_app, g, jsonify, request

import cb_delivery_service
import config
import countries
import maintenance
import order_service
import payment_providers
import payment_service
import stock_alerts
from auth import require_login
from database import db
from routes import cross_border, phone_verify
from helpers import (TOO_MANY_MESSAGE, int_arg, iso, json_body, too_many_requests)
import platform_settings
import subscription_service
from shipping import cartquote, shipments as shipping_shipments
from shipping.maps_common import valid_coordinates
from shipping.money import naira_to_kobo
from shipping.pricing import DeliveryUnavailable

bp = Blueprint('orders', __name__)
ORDER_REF = re.compile(config.ORDER_REF_PATTERN)


def _shop_open_or_raise(con, trader_id):
    """New orders are paused while a shop is on vacation (the buyer is told when it is back)."""
    from routes.trader_tools import vacation_active
    t = con.execute('SELECT store_name, first_name, vacation_on, vacation_until FROM users WHERE id=%s', (trader_id,)).fetchone()
    if t and vacation_active(t):
        back = f" It is back on {t['vacation_until'].astimezone(timezone(timedelta(hours=1))).strftime('%d %b %Y')}." if t['vacation_until'] else ''
        raise CheckoutError(f"{t['store_name'] or t['first_name']} is on vacation and is not taking new orders.{back} Remove its items from your cart to continue.")


class CheckoutError(Exception):
    """A problem the buyer should be told about (out of stock, product removed, ...)."""

    def __init__(self, message, status=409):
        super().__init__(message)
        self.message, self.status = message, status


def _order_dict(order, items, deliveries=()):
    """An order row plus its items, shaped for the frontend."""
    data = dict(order)
    data['total'] = float(data['total'])
    for key in ('created_at', 'paid_at', 'expires_at'):
        data[key] = iso(data.get(key))
    data.pop('buyer_id', None)
    data['items'] = [{**dict(item), 'unit_price': float(item['unit_price']), 'delivery_fee': float(item.get('delivery_fee') or 0)} for item in items]
    data['delivery'] = list(deliveries)
    return data


# ----------------------------------------------------------------------------- checkout

def _parse_cart(items):
    """Merge duplicate lines. Returns (product_quantities, deal_quantities, offer_quantities); raises ValueError on a bad line."""
    product_quantities, deal_quantities, offer_quantities = {}, {}, {}
    for item in items:
        quantity = int(item['quantity'])
        if quantity < 1 or quantity > 1000:
            raise ValueError
        if item.get('offer_id') is not None:
            offer_id = int(item['offer_id'])
            offer_quantities[offer_id] = offer_quantities.get(offer_id, 0) + quantity
        elif item.get('deal_id') is not None:
            deal_id = int(item['deal_id'])
            deal_quantities[deal_id] = deal_quantities.get(deal_id, 0) + quantity
        else:
            product_id = int(item['product_id'])
            product_quantities[product_id] = product_quantities.get(product_id, 0) + quantity
    return product_quantities, deal_quantities, offer_quantities


def _dropoff(shipping, country=None):
    """The buyer's delivery point as stored on shipments: contact + address + coordinates (when given and inside the delivery country)."""
    out = {key: str(shipping.get(key, '')).strip() for key in ('name', 'phone', 'address', 'city', 'state', 'area', 'landmark')}
    out['geo_source'] = str(shipping.get('geo_source', ''))[:12]
    try:
        lat, lng = shipping.get('latitude'), shipping.get('longitude')
        if lat not in (None, '') and lng not in (None, '') and valid_coordinates(float(lat), float(lng), country or g.user.get('country')):
            out['latitude'], out['longitude'] = round(float(lat), 6), round(float(lng), 6)
        else:
            out['latitude'] = out['longitude'] = None
    except (TypeError, ValueError):
        out['latitude'] = out['longitude'] = None
    return out


def _priced_traders(con, product_lines, offer_lines):
    """Traders in this (home-country) cart whose delivery is priced by their country's distance engine, and the subset whose delivery Stech Mart
    performs (so it receives the fee). Everyone else keeps the flat rule or the country's price card."""
    ids = {r['trader_id'] for r, _ in product_lines}
    for offer, _q in offer_lines:
        row = con.execute('SELECT trader_id FROM products WHERE id=%s', (offer['product_id'],)).fetchone()
        ids.add(row['trader_id'])
    priced, platform, flags = set(), set(), {}
    for r in con.execute("SELECT id, country FROM users WHERE id = ANY(%s) AND delivery_mode='dynamic'", (list(ids),)).fetchall():
        flag = flags.setdefault(r['country'] or 'ng', platform_settings.delivery_flags(con, r['country'] or 'ng'))
        if flag['dynamic']:
            priced.add(r['id'])
            if flag['platform']:
                platform.add(r['id'])
    return priced, platform


def _cross_border_quote(con, product_lines, offer_lines, deal_lines, product_rows, dropoff):
    """For a cart from another country: the whole price in the buyer's currency, delivery from the destination admins' price card. None for a home-country cart."""
    buyer = g.user.get('country') or countries.DEFAULT_COUNTRY
    trader_ids = {r['trader_id'] for r in product_rows.values()} | {r['trader_id'] for r, _ in deal_lines}
    shops = {r['id']: r['country'] for r in con.execute('SELECT id, country FROM users WHERE id = ANY(%s)', (list(trader_ids),)).fetchall()}
    if all(c == buyer for c in shops.values()):
        return None
    origins = set(shops.values())
    if len(origins) != 1 or buyer in origins:
        raise CheckoutError('Items from different countries cannot be paid together. Please buy them in separate orders.')
    origin = origins.pop()
    for tid in trader_ids:
        if not countries.can_buy_from(con, buyer, tid):
            raise CheckoutError('A shop in your cart does not deliver to your country. Please remove it.')
    provider, pay_currency = payment_providers.provider_for_country(con, buyer)
    if not provider:
        raise CheckoutError('Online payment is not available in your country yet.', 503)
    o = countries.country_row(con, origin)
    fx = countries.fx_rate(con, o['currency'], pay_currency)
    if fx is None:
        raise CheckoutError('Prices for that country are not ready yet.', 503)
    total = sum((r['price'] * q for r, q in product_lines), Decimal('0')) + sum((min(of['amount'], product_rows[of['product_id']]['price']) * q for of, q in offer_lines), Decimal('0')) \
        + sum((r['price'] * q for r, q in deal_lines), Decimal('0'))
    items_minor = countries.convert_minor(total, o['currency'], pay_currency, fx[0], fx[1])
    try:
        priced = cb_delivery_service.price_cart(con, origin, buyer, pay_currency, product_lines, offer_lines, deal_lines, product_rows, dropoff)
    except cb_delivery_service.CargoError as error:
        raise CheckoutError(error.message, error.status)
    d = countries.country_row(con, buyer)
    delivery = priced['delivery_minor']
    return {'cross_border': True, 'currency': pay_currency, 'symbol': d['currency_symbol'], 'ships_from': priced['ships_from'],
            'items_total': float(countries.minor_to_major(items_minor, pay_currency)), 'delivery_total': float(countries.minor_to_major(delivery, pay_currency)),
            'charge_total': float(countries.minor_to_major(items_minor + delivery, pay_currency)), 'eta_min': priced['eta_min'], 'eta_max': priced['eta_max'],
            'parts': [{'label': x['label'], 'amount': float(countries.minor_to_major(x['minor'], pay_currency))} for x in priced['parts']],
            'cargo': priced['cargo'], 'customs_note': bool(priced['cargo']),
            'shipments': [], 'discount_total': 0, 'full_fee_total': 0, 'quote_id': ''}


@bp.post('/api/checkout/quote')
@require_login
def checkout_quote():
    """Price delivery for the cart BEFORE paying. Returns a quote id (single use, expires) and an itemised breakdown per seller."""
    if too_many_requests('checkout_quote', 40, 600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    data = json_body()
    items, shipping = data.get('items') or [], data.get('shipping') or {}
    if not items or not isinstance(items, list) or len(items) > 100 or not isinstance(shipping, dict):
        return jsonify(error='Your cart is empty.'), 400
    try:
        product_quantities, deal_quantities, offer_quantities = _parse_cart(items)
    except (KeyError, TypeError, ValueError):
        return jsonify(error='Your cart contains an invalid item or quantity.'), 400
    dropoff = _dropoff(shipping)
    try:
        with db() as con:
            offer_lines, offered = [], {}
            for offer_id in sorted(offer_quantities):
                offer = con.execute("SELECT id, product_id, amount, quantity, delivery_fee, (status='accepted' AND expires_at > NOW() AND order_id IS NULL) AS usable "
                                    'FROM chat_offers WHERE id=%s AND buyer_id=%s', (offer_id, g.user['id'])).fetchone()
                if not offer or not offer['usable'] or offer_quantities[offer_id] > offer['quantity']:
                    raise CheckoutError('A negotiated price in your cart has expired or was already used.')
                offer_lines.append((offer, offer_quantities[offer_id]))
                offered[offer['product_id']] = offered.get(offer['product_id'], 0) + offer_quantities[offer_id]
            product_rows, product_lines = {}, []
            for product_id in sorted(set(product_quantities) | set(offered)):
                row = con.execute('SELECT id,trader_id,name,price,stock,show_quantity,delivery_fee,delivery_kind,delivery_per_km FROM products WHERE id=%s AND is_active', (product_id,)).fetchone()
                if not row:
                    raise CheckoutError('A product in your cart is no longer available.')
                if row['trader_id'] == g.user['id']:
                    raise CheckoutError(f"{row['name']} is from your own shop. Please remove it from your cart.")
                _shop_open_or_raise(con, row['trader_id'])
                product_rows[product_id] = row
                if product_quantities.get(product_id):
                    product_lines.append((row, product_quantities[product_id]))
            deal_lines = []
            for deal_id in sorted(deal_quantities):
                row = con.execute('SELECT id,trader_id,title,price FROM flash_deals WHERE id=%s AND sold_at IS NULL AND ends_at > NOW()', (deal_id,)).fetchone()
                if not row or row['trader_id'] == g.user['id']:
                    raise CheckoutError('A Fast Finger deal in your cart has ended or sold out.')
                deal_lines.append((row, deal_quantities[deal_id]))
            cb = _cross_border_quote(con, product_lines, offer_lines, deal_lines, product_rows, dropoff)
            if cb:
                return jsonify(**cb)
            shop_fee = cartquote.shop_flat_fees(product_quantities, product_rows, offer_lines)
            priced, _platform = _priced_traders(con, product_lines, offer_lines)
            try:
                shop_fee, eta = cross_border.domestic_fees(con, g.user.get('country') or countries.DEFAULT_COUNTRY, shop_fee, product_lines, offer_lines, deal_lines, product_rows, skip=priced)
            except ValueError as error:
                raise CheckoutError(str(error), 409)
            groups = cartquote.groups_from_cart(con, product_lines, offer_lines, deal_lines, product_rows, shop_fee)
            quote = shipping_shipments.quote_groups(con, groups, dropoff)
            fp = cartquote.fingerprint([sorted(product_quantities.items()), sorted(deal_quantities.items()), sorted(offer_quantities.items())], dropoff)
            quote_id, expires = cartquote.create_quote(con, g.user['id'], fp, quote)
            view = cartquote.buyer_view(con, quote)
    except CheckoutError as error:
        return jsonify(error=error.message), error.status
    except DeliveryUnavailable as error:
        return jsonify(error=str(error)), error.status
    return jsonify(quote_id=quote_id, expires_at=iso(expires), **view, **({'eta_min': eta[0], 'eta_max': eta[1]} if eta else {}))

@bp.post('/api/checkout')
@require_login
def checkout():
    """Reserve the stock under row locks, create the order, then hand the buyer to Paystack to pay.

    Buyers and traders can both buy; nobody can buy from their own shop.
    """
    data = json_body()
    items, shipping = data.get('items') or [], data.get('shipping') or {}
    if not items:
        return jsonify(error='Your cart is empty.'), 400
    if not isinstance(items, list) or len(items) > 100:
        return jsonify(error='Your cart contains too many or invalid items.'), 400
    if not isinstance(shipping, dict):
        return jsonify(error='Enter your delivery details.'), 400

    # --- a phone must be verified before the first paid order (only when SMS verification is switched on)
    if phone_verify.required_for(g.user):
        with db() as con:
            first = not con.execute('SELECT 1 FROM orders WHERE buyer_id=%s AND paid_at IS NOT NULL LIMIT 1', (g.user['id'],)).fetchone()
        if first:
            return phone_verify.gate(g.user)

    # --- validate delivery details
    ship = {key: str(shipping.get(key, '')).strip() for key in ('name', 'phone', 'address', 'city', 'state')}
    if not all(ship.values()):
        return jsonify(error='Enter your full name, phone number, delivery address, city and state.'), 400
    limits = {'name': 160, 'phone': 40, 'address': 400, 'city': 80, 'state': 80}
    if any(len(ship[key]) > limit for key, limit in limits.items()):
        return jsonify(error='One of the delivery details is too long.'), 400

    # --- validate the cart. Each line is a product ({product_id}) or a Fast Finger deal ({deal_id}).
    #     Duplicate lines of the same product/deal are merged.
    try:
        product_quantities, deal_quantities, offer_quantities = _parse_cart(items)
    except (KeyError, TypeError, ValueError):
        return jsonify(error='Your cart contains an invalid item or quantity.'), 400

    maintenance.run_periodically(force=True)       # give back stock from expired orders first
    try:
        with db() as con:
            total = Decimal('0.00')
            product_lines, deal_lines, offer_lines = [], [], []

            # Negotiated prices first (locked in id order): each must belong to THIS buyer, be accepted, unexpired and unused.
            for offer_id in sorted(offer_quantities):
                offer = con.execute("SELECT id, product_id, amount, quantity, delivery_fee, (status='accepted' AND expires_at > NOW() AND order_id IS NULL) AS usable "
                                    'FROM chat_offers WHERE id=%s AND buyer_id=%s FOR UPDATE', (offer_id, g.user['id'])).fetchone()
                if not offer or not offer['usable']:
                    raise CheckoutError('A negotiated price in your cart has expired or was already used. Please remove it or ask the trader again.')
                if offer_quantities[offer_id] > offer['quantity']:
                    raise CheckoutError(f"The agreed price is for up to {offer['quantity']} of this item.")
                offer_lines.append((offer, offer_quantities[offer_id]))
            offered = {}
            for offer, quantity in offer_lines:
                offered[offer['product_id']] = offered.get(offer['product_id'], 0) + quantity

            # Lock products first, then deals, each in id order, so two checkouts can never wait on each other.
            product_rows = {}
            for product_id in sorted(set(product_quantities) | set(offered)):
                quantity = product_quantities.get(product_id, 0)
                needed = quantity + offered.get(product_id, 0)
                row = con.execute('SELECT id,trader_id,name,price,stock,show_quantity,delivery_fee,delivery_kind,delivery_per_km FROM products WHERE id=%s AND is_active FOR UPDATE',
                                  (product_id,)).fetchone()
                if not row:
                    raise CheckoutError('A product in your cart is no longer available.')
                if row['trader_id'] == g.user['id']:
                    raise CheckoutError(f"{row['name']} is from your own shop. Please remove it from your cart.")
                _shop_open_or_raise(con, row['trader_id'])
                if row['stock'] < needed:
                    if row['show_quantity']:
                        raise CheckoutError(f"Only {row['stock']} of {row['name']} remain in stock.")
                    # The trader chose to show just "In stock", so don't reveal how many are left.
                    raise CheckoutError(f"There isn't enough stock of {row['name']} for that quantity. Please lower it.")
                product_rows[product_id] = row
                if quantity:
                    total += row['price'] * quantity
                    product_lines.append((row, quantity))
            for offer, quantity in offer_lines:
                total += min(offer['amount'], product_rows[offer['product_id']]['price']) * quantity      # never above the current list price

            for deal_id in sorted(deal_quantities):
                quantity = deal_quantities[deal_id]
                # "live" is decided by the database clock: not sold, and the countdown has not reached zero.
                row = con.execute('SELECT id,trader_id,title,price,quantity,(sold_at IS NULL AND ends_at > NOW()) AS live '
                                  'FROM flash_deals WHERE id=%s FOR UPDATE', (deal_id,)).fetchone()
                if not row or not row['live'] or row['quantity'] < 1:
                    raise CheckoutError('A Fast Finger deal in your cart has ended or sold out.')
                if row['trader_id'] == g.user['id']:
                    raise CheckoutError(f"{row['title']} is your own deal. Please remove it from your cart.")
                if row['quantity'] < quantity:
                    raise CheckoutError(f"Only {row['quantity']} left of {row['title']} at the deal price.")
                total += row['price'] * quantity                      # the DEAL price, never the original price
                deal_lines.append((row, quantity))

            # --- which country is the buyer in, and are all the shops in one country they may buy from?
            buyer_country = g.user.get('country') or countries.DEFAULT_COUNTRY
            trader_ids = {row['trader_id'] for row in product_rows.values()} | {row['trader_id'] for row, _ in deal_lines}
            shop_countries = {r['id']: r['country'] for r in con.execute('SELECT id, country FROM users WHERE id = ANY(%s)', (list(trader_ids),)).fetchall()}
            cross = any(c != buyer_country for c in shop_countries.values())
            origin = None
            if cross:
                origins = set(shop_countries.values())
                if len(origins) != 1 or buyer_country in origins:
                    raise CheckoutError('Items from different countries cannot be paid together. Please buy them in separate orders.')
                origin = origins.pop()
                for trader_id in trader_ids:
                    if not countries.can_buy_from(con, buyer_country, trader_id):
                        raise CheckoutError('A shop in your cart does not deliver to your country. Please remove it.')
            provider, pay_currency = payment_providers.provider_for_country(con, buyer_country)
            if not provider:
                raise CheckoutError('Online payment is not available in your country yet. Please try again later.', 503)
            origin_currency = countries.country_row(con, origin or buyer_country)['currency']
            charge_minor, cb_delivery_minor, fx_effective, fresh, quote_id, fee_to_charge, dynamic_traders = None, 0, Decimal('1'), None, '', {}, set()
            cb_hold_pids, cb_eta_max = set(), None

            if cross:
                # Cross-border: the destination country's admins set the delivery price; the platform collects it. Items are charged in the buyer's money.
                fx = countries.fx_rate(con, origin_currency, pay_currency)
                if fx is None:
                    raise CheckoutError('Prices for that country are not ready yet. Please try again later.', 503)
                fx_effective = fx[0] * (1 + fx[1] / 100)
                items_minor = countries.convert_minor(total, origin_currency, pay_currency, fx[0], fx[1])
                try:
                    priced = cb_delivery_service.price_cart(con, origin, buyer_country, pay_currency, product_lines, offer_lines, deal_lines, product_rows, _dropoff(shipping, buyer_country))
                except cb_delivery_service.CargoError as error:
                    raise CheckoutError(error.message, error.status)
                cb_delivery_minor = priced['platform_fee_minor']                 # Stech Mart's delivery: collected by the platform
                charge_minor = items_minor + priced['delivery_minor']
                cb_hold_pids, cb_eta_max = priced['cargo_pids'], priced['eta_max']
                self_fees = priced['self_fees']                                  # a trader who delivers themselves is credited their own fee (origin money)
                total += sum(self_fees.values(), Decimal('0'))
                shop_fee = dict(self_fees)
                fee_to_charge = dict(self_fees)
            else:
                # Delivery: each shop charges its highest item fee once, however many of its items are bought.
                # The fee is kept on that shop's first line and is never part of the marketplace commission.
                shop_fee = cartquote.shop_flat_fees(product_quantities, product_rows, offer_lines)
                priced, platform_traders = _priced_traders(con, product_lines, offer_lines)
                try:
                    shop_fee, _eta = cross_border.domestic_fees(con, buyer_country, shop_fee, product_lines, offer_lines, deal_lines, product_rows, skip=priced)
                except ValueError as error:
                    raise CheckoutError(str(error), 409)
                # Delivery priced by the engine (dynamic-mode traders) or by the flat rule (everyone else): one shipment per trader.
                dropoff = _dropoff(shipping)
                groups = cartquote.groups_from_cart(con, product_lines, offer_lines, deal_lines, product_rows, shop_fee)
                dynamic_traders = {tid for tid in priced if tid in groups and groups[tid]['lines']}
                fp = cartquote.fingerprint([sorted(product_quantities.items()), sorted(deal_quantities.items()), sorted(offer_quantities.items())], dropoff)
                quote_id = str(data.get('quote_id') or '')[:60]
                if dynamic_traders and not quote_id:
                    raise CheckoutError('Please review your delivery price before paying.', 409)
                if quote_id:
                    stored = cartquote.load_quote(con, quote_id, g.user['id'], fp)
                fresh = shipping_shipments.quote_groups(con, groups, dropoff)        # the price is calculated again from live data
                if quote_id and fresh['delivery_total_kobo'] != stored['delivery_total_kobo']:
                    raise CheckoutError('The delivery price changed. Please review the new price before paying.', 409)
                for dynamic_id in dynamic_traders:
                    shop_fee.pop(dynamic_id, None)                  # a platform-delivered shop's fee is the platform's service: it is NOT the trader's income
                for sh in fresh['shipments']:                       # ...but when the trader delivers, the engine's price becomes their own delivery fee
                    if sh['trader_id'] in dynamic_traders and sh['trader_id'] not in platform_traders:
                        shop_fee[sh['trader_id']] = Decimal(sh['buyer_fee_kobo']) / 100
                fee_to_charge = dict(shop_fee)
                total += sum(shop_fee.values(), Decimal('0.00')) + Decimal(sum(sh['buyer_fee_kobo'] for sh in fresh['shipments'] if sh['trader_id'] in platform_traders)) / 100
                charge_minor = None if pay_currency == 'NGN' else countries.to_minor(total, pay_currency)

            hold_minutes = config.ORDER_HOLD_MINUTES
            if any(row['stock'] <= config.LOW_STOCK_LIMIT for row in product_rows.values()):
                hold_minutes = min(hold_minutes, config.LOW_STOCK_HOLD_MINUTES)    # nearly sold out: do not lock the stock for long
            order = con.execute(
                "INSERT INTO orders(buyer_id,total,status,shipping_name,shipping_phone,shipping_address,shipping_city,"
                "shipping_state,expires_at,currency,buyer_country,buyer_currency,fx_rate,charge_minor,cb_delivery_minor,payment_provider) "
                "VALUES(%s,%s,'Awaiting payment',%s,%s,%s,%s,%s, NOW() + %s::int * INTERVAL '1 minute',%s,%s,%s,%s,%s,%s,%s) "
                "RETURNING id",
                (g.user['id'], total, ship['name'], ship['phone'], ship['address'], ship['city'], ship['state'],
                 hold_minutes, origin_currency, buyer_country, pay_currency, fx_effective, charge_minor, cb_delivery_minor, provider)).fetchone()
            reference = f"SMP-{order['id']}-{secrets.token_hex(6)}"
            con.execute('UPDATE orders SET payment_reference=%s WHERE id=%s', (reference, order['id']))

            for row, quantity in product_lines:                       # reserve the stock for this order
                con.execute('INSERT INTO order_items(order_id,product_id,trader_id,product_name,quantity,unit_price,delivery_fee) VALUES(%s,%s,%s,%s,%s,%s,%s)',
                            (order['id'], row['id'], row['trader_id'], row['name'], quantity, row['price'], fee_to_charge.pop(row['trader_id'], Decimal('0'))))
                con.execute('UPDATE products SET stock = stock - %s WHERE id=%s', (quantity, row['id']))
                stock_alerts.after_sale(con, row['id'])
            for offer, quantity in offer_lines:                       # the negotiated price, recorded per line, then the offer is used up
                row = product_rows[offer['product_id']]
                price = min(offer['amount'], row['price'])
                con.execute('INSERT INTO order_items(order_id,product_id,trader_id,product_name,quantity,unit_price,delivery_fee) VALUES(%s,%s,%s,%s,%s,%s,%s)',
                            (order['id'], row['id'], row['trader_id'], row['name'], quantity, price, fee_to_charge.pop(row['trader_id'], Decimal('0'))))
                con.execute('UPDATE products SET stock = stock - %s WHERE id=%s', (quantity, row['id']))
                con.execute("UPDATE chat_offers SET status='used', order_id=%s WHERE id=%s", (order['id'], offer['id']))
            for row, quantity in deal_lines:                          # reserve the deal quantity; a deal with none left shows "Sold"
                con.execute('INSERT INTO order_items(order_id,deal_id,trader_id,product_name,quantity,unit_price) VALUES(%s,%s,%s,%s,%s,%s)',
                            (order['id'], row['id'], row['trader_id'], row['title'], quantity, row['price']))
                con.execute('UPDATE flash_deals SET quantity = quantity - %s, '
                            'sold_at = CASE WHEN quantity - %s <= 0 THEN COALESCE(sold_at, NOW()) ELSE sold_at END WHERE id=%s',
                            (quantity, quantity, row['id']))
            if cb_hold_pids and cb_eta_max is not None:       # cargo takes a while: escrow is held until the slowest delivery day + 14 days
                con.execute('UPDATE order_items SET hold_until = NOW() + make_interval(days => %s) WHERE order_id=%s AND product_id = ANY(%s)',
                            (int(cb_eta_max) + cb_delivery_service.CARGO_EXTRA_HOLD_DAYS, order['id'], list(cb_hold_pids)))
            if fresh:
                shipping_shipments.save_shipments(con, order['id'], g.user['id'], fresh, quote_id or None)
            if quote_id:
                con.execute('UPDATE delivery_quotes SET order_id=%s WHERE id=%s AND order_id IS NULL', (order['id'], quote_id))
    except DeliveryUnavailable as error:
        return jsonify(error=str(error)), error.status
    except CheckoutError as error:
        return jsonify(error=error.message), error.status
    except psycopg.Error:
        current_app.logger.exception('Checkout failed')
        return jsonify(error='We could not create the order. Please try again.'), 500

    try:
        url = payment_providers.initialize(provider, order['id'], reference, g.user['email'],
                                           charge_minor if charge_minor is not None else naira_to_kobo(total), pay_currency)
    except Exception:    # noqa: BLE001
        current_app.logger.exception('Payment initialize failed')
        with db() as con:                                                 # give the stock back straight away
            order_service.cancel_unpaid_order(con, order['id'], 'Cancelled')
        return jsonify(error='We could not reach the payment provider. Your cart is unchanged, please try again.'), 502
    return jsonify(message=f"Order #{order['id']} created. Redirecting to payment…",
                   order_id=order['id'], total=float(total), authorization_url=url)


# ----------------------------------------------------------------------------- order history
@bp.get('/api/orders')
@require_login
def my_orders():
    """The signed-in buyer's recent orders with their items and delivery progress."""
    maintenance.run_periodically()
    with db() as con:
        # paging: ?before=<last order id seen>&limit=20, optional search ?q=<order number or product name>
        limit = int_arg('limit', 20, 1, 50)
        before = int_arg('before', 0, 0, 2**62)
        term = str(request.args.get('q', '')).strip().lstrip('#')[:60]
        sql, args = 'SELECT * FROM orders o WHERE o.buyer_id=%s', [g.user['id']]
        if before:
            sql += ' AND o.id < %s'; args.append(before)
        if term:
            sql += ' AND (o.id::text = %s OR EXISTS (SELECT 1 FROM order_items x WHERE x.order_id = o.id AND x.product_name ILIKE %s))'
            args += [term, f'%{term}%']
        orders = con.execute(sql + ' ORDER BY o.id DESC LIMIT %s', args + [limit]).fetchall()
        items = con.execute("""SELECT oi.id, oi.order_id, oi.product_id, oi.deal_id, oi.product_name AS name, oi.quantity,
                  oi.unit_price, oi.delivery_fee, oi.fulfilment_status, COALESCE(p.image, d.image, '') AS image, COALESCE(u.store_name, '') AS store_name, u.username AS trader_username, r.stars AS my_rating,
                  oi.escrow_status, (oi.delivery_code IS NOT NULL) AS has_code, (oi.code_scanned_at IS NOT NULL) AS scanned,
                  (SELECT status FROM disputes WHERE order_item_id = oi.id ORDER BY id DESC LIMIT 1) AS dispute_status,
                  COALESCE((SELECT json_agg(json_build_object('text', m.body, 'created_at', m.created_at) ORDER BY m.id)
                            FROM order_item_messages m WHERE m.order_item_id = oi.id), '[]'::json) AS trader_messages
               FROM order_items oi
               LEFT JOIN products p ON p.id = oi.product_id
               LEFT JOIN flash_deals d ON d.id = oi.deal_id            -- NULL once a deal has been removed (the order line stays)
               LEFT JOIN users u ON u.id = oi.trader_id
               LEFT JOIN trader_ratings r ON r.order_item_id = oi.id
               WHERE oi.order_id = ANY(%s) ORDER BY oi.id""", ([o['id'] for o in orders],)).fetchall()
        # what the buyer paid for delivery, per seller (no courier cost, no pickup address)
        ships = con.execute("""SELECT s.order_id, s.status, s.pricing_mode, s.full_fee_kobo, s.buyer_fee_kobo, s.distance_m, s.courier_name, s.tracking_ref,
                                      COALESCE(NULLIF(u.store_name, ''), u.username) AS shop
                               FROM shipments s JOIN users u ON u.id = s.trader_id WHERE s.order_id = ANY(%s) ORDER BY s.id""", ([o['id'] for o in orders],)).fetchall()
    by_order, deliveries = defaultdict(list), defaultdict(list)
    for item in items:
        by_order[item['order_id']].append(item)
    for sh in ships:
        deliveries[sh['order_id']].append({'shop': sh['shop'], 'status': sh['status'], 'mode': sh['pricing_mode'], 'delivery_fee': sh['full_fee_kobo'] / 100,
                                           'you_paid': sh['buyer_fee_kobo'] / 100, 'distance_km': round(sh['distance_m'] / 1000, 1),
                                           'courier_name': sh['courier_name'], 'tracking_ref': sh['tracking_ref']})
    return jsonify([_order_dict(order, by_order[order['id']], deliveries[order['id']]) for order in orders])


# ----------------------------------------------------------------------------- payment confirmation
@bp.post('/api/orders/verify')
@require_login
def verify_order():
    """After Paystack sends the buyer back, ask Paystack if the payment really went through."""
    reference = str((json_body()).get('reference', '')).strip()
    match = ORDER_REF.match(reference)
    if not match:
        return jsonify(error='That payment reference is not valid.'), 400
    order_id = int(match.group(1))
    with db() as con:
        order = con.execute('SELECT id,status,payment_provider FROM orders WHERE id=%s AND buyer_id=%s', (order_id, g.user['id'])).fetchone()
    if not order:
        return jsonify(error='Order not found.'), 404
    provider = order['payment_provider'] or 'paystack'
    if not payment_providers.ready(provider):
        return jsonify(error='That payment reference is not valid.'), 400
    try:
        data = payment_providers.verify(provider, reference)
    except Exception:    # noqa: BLE001
        current_app.logger.exception('Paystack verify failed')
        return jsonify(error='We could not reach the payment provider. Please check your orders again in a minute.'), 502

    if not data or not data.get('paid'):
        return jsonify(order_id=order_id, paid=False, status=order['status'],
                       message='Payment was not completed. You can pay again from My orders before the order expires.')
    status = order_service.settle_payment(order_id, reference, data['amount_minor'], data.get('currency'), current_app.logger)
    messages = {'Paid': 'Payment received. Thank you! The trader has been notified.',
                'Refund needed': 'Your payment arrived after the order expired and the items sold out. We will refund you.'}
    return jsonify(order_id=order_id, paid=status == 'Paid', status=status,
                   message=messages.get(status, 'We received your payment but could not confirm it yet. Please contact support.'))


@bp.post('/api/orders/<int:order_id>/pay')
@require_login
def pay_order(order_id):
    """Pay again for an unpaid order that is still being held."""
    reference = f'SMP-{order_id}-{secrets.token_hex(6)}'
    with db() as con:
        order = con.execute('SELECT id,total,status,expires_at,payment_provider,buyer_currency,charge_minor FROM orders WHERE id=%s AND buyer_id=%s FOR UPDATE',
                            (order_id, g.user['id'])).fetchone()
        if not order:
            return jsonify(error='Order not found.'), 404
        provider = order['payment_provider'] or 'paystack'
        if not payment_providers.ready(provider):
            return jsonify(error='Online payment is not set up yet.'), 503
        expired = order['expires_at'] and order['expires_at'] < datetime.now(order['expires_at'].tzinfo)
        if order['status'] != 'Awaiting payment' or expired:
            return jsonify(error='This order can no longer be paid. Please place a new order.'), 409
        con.execute('UPDATE orders SET payment_reference=%s WHERE id=%s', (reference, order_id))
    try:
        minor = order['charge_minor'] if order['charge_minor'] is not None else naira_to_kobo(order['total'])
        url = payment_providers.initialize(provider, order_id, reference, g.user['email'], minor, order['buyer_currency'] or 'NGN')
    except Exception:    # noqa: BLE001
        current_app.logger.exception('Payment initialize failed')
        return jsonify(error='We could not reach the payment provider. Please try again.'), 502
    return jsonify(authorization_url=url)


@bp.post('/api/orders/<int:order_id>/cancel')
@require_login
def cancel_order(order_id):
    """Cancel an unpaid order; its items go back on sale."""
    with db() as con:
        order = con.execute('SELECT id FROM orders WHERE id=%s AND buyer_id=%s FOR UPDATE', (order_id, g.user['id'])).fetchone()
        if not order:
            return jsonify(error='Order not found.'), 404
        if not order_service.cancel_unpaid_order(con, order_id, 'Cancelled'):
            return jsonify(error='Only unpaid orders can be cancelled here. For a paid order, please contact the trader.'), 409
    return jsonify(message='Order cancelled and the items were returned to stock.')


@bp.post('/api/paystack/webhook')
def paystack_webhook():
    """Process signed Paystack payment and subscription events."""
    if not config.PAYSTACK_SECRET_KEY:
        return '', 503

    raw = request.get_data()
    if not payment_service.webhook_signature_is_valid(
        raw,
        request.headers.get('x-paystack-signature', '')
    ):
        order_service.log_payment_event('webhook', 'bad signature', result='rejected')
        return '', 401

    try:
        event = json.loads(raw or b'{}')
        if not isinstance(event, dict):
            return '', 400

        event_name = event.get('event')
        data = event.get('data') or {}

        if event_name == 'charge.success':
            reference = str(data.get('reference', ''))

            if reference.startswith('SMP-SUB-'):
                with db() as con:
                    result = subscription_service.settle_trader_subscription_payment(
                        con,
                        reference,
                        int(data.get('amount', 0)),
                        data.get('currency'),
                        data.get('id')
                    )

                order_service.log_payment_event('webhook', 'subscription charge', reference, result=str(result))
                if result == 'amount_mismatch':
                    current_app.logger.error(
                        'Subscription payment amount or currency mismatch for %s.',
                        reference
                    )
            else:
                match = ORDER_REF.match(reference)
                if match:
                    order_service.settle_payment(
                        int(match.group(1)),
                        reference,
                        int(data.get('amount', 0)),
                        data.get('currency'),
                        current_app.logger,
                        source='webhook'
                    )

        elif event_name in ('transfer.success', 'transfer.failed', 'transfer.reversed'):
            import payout_transfer_service
            payout_transfer_service.handle_webhook(None, event_name, data)

        elif event_name == 'subscription.create':
            with db() as con:
                linked = subscription_service.attach_paystack_subscription(con, data)

            if not linked:
                current_app.logger.error(
                    'Could not link Paystack subscription event to a trader.'
                )
                return '', 500

        elif event_name == 'invoice.update':
            if data.get('paid') and data.get('status') == 'success':
                with db() as con:
                    applied = subscription_service.apply_paystack_invoice_update(con, data)

                if not applied:
                    current_app.logger.error(
                        'Could not link successful Paystack invoice to a trader subscription.'
                    )
                    return '', 500
        elif event_name in (
            'invoice.payment_failed',
            'subscription.not_renew',
            'subscription.disable'
        ):
            with db() as con:
                updated = subscription_service.mark_paystack_subscription_nonrenewing(
                    con,
                    data
                )

            if not updated:
                current_app.logger.error(
                    'Could not link Paystack non-renewal event to a trader subscription.'
                )
                return '', 500                
        
                

    except Exception:
        current_app.logger.exception('Webhook processing failed')
        return '', 500

    return '', 200
