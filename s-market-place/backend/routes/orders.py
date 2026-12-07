"""Buying: checkout, paying with Paystack, and the buyer's order history."""
import json
import re
import secrets
from collections import defaultdict
from datetime import datetime
from decimal import Decimal

import psycopg
from flask import Blueprint, current_app, g, jsonify, request

import config
import maintenance
import order_service
import payment_service
import stock_alerts
from auth import require_login
from database import db
from helpers import (int_arg, iso, json_body)
import subscription_service

bp = Blueprint('orders', __name__)
ORDER_REF = re.compile(config.ORDER_REF_PATTERN)


class CheckoutError(Exception):
    """A problem the buyer should be told about (out of stock, product removed, ...)."""

    def __init__(self, message, status=409):
        super().__init__(message)
        self.message, self.status = message, status


def _order_dict(order, items):
    """An order row plus its items, shaped for the frontend."""
    data = dict(order)
    data['total'] = float(data['total'])
    for key in ('created_at', 'paid_at', 'expires_at'):
        data[key] = iso(data.get(key))
    data.pop('buyer_id', None)
    data['items'] = [{**dict(item), 'unit_price': float(item['unit_price']), 'delivery_fee': float(item.get('delivery_fee') or 0)} for item in items]
    return data


# ----------------------------------------------------------------------------- checkout
@bp.post('/api/checkout')
@require_login
def checkout():
    """Reserve the stock under row locks, create the order, then hand the buyer to Paystack to pay.

    Buyers and traders can both buy; nobody can buy from their own shop.
    """
    if not config.PAYSTACK_SECRET_KEY:
        return jsonify(error='Online payment is not set up yet. Please try again later.'), 503
    data = json_body()
    items, shipping = data.get('items') or [], data.get('shipping') or {}
    if not items:
        return jsonify(error='Your cart is empty.'), 400
    if not isinstance(items, list) or len(items) > 100:
        return jsonify(error='Your cart contains too many or invalid items.'), 400
    if not isinstance(shipping, dict):
        return jsonify(error='Enter your delivery details.'), 400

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
        product_quantities, deal_quantities, offer_quantities = {}, {}, {}
        for item in items:
            quantity = int(item['quantity'])
            if quantity < 1 or quantity > 1000:
                raise ValueError
            if item.get('offer_id') is not None:                 # a price agreed in chat: the offer decides product, price and the most that can be bought
                offer_id = int(item['offer_id'])
                offer_quantities[offer_id] = offer_quantities.get(offer_id, 0) + quantity
            elif item.get('deal_id') is not None:
                deal_id = int(item['deal_id'])
                deal_quantities[deal_id] = deal_quantities.get(deal_id, 0) + quantity
            else:
                product_id = int(item['product_id'])
                product_quantities[product_id] = product_quantities.get(product_id, 0) + quantity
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
                row = con.execute('SELECT id,trader_id,name,price,stock,show_quantity,delivery_fee FROM products WHERE id=%s AND is_active FOR UPDATE',
                                  (product_id,)).fetchone()
                if not row:
                    raise CheckoutError('A product in your cart is no longer available.')
                if row['trader_id'] == g.user['id']:
                    raise CheckoutError(f"{row['name']} is from your own shop. Please remove it from your cart.")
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

            # Delivery: each shop charges its highest item fee once, however many of its items are bought.
            # The fee is kept on that shop's first line and is never part of the marketplace commission.
            shop_fee = {}
            for product_id in product_quantities:                     # plain lines use the product's own fee
                row = product_rows[product_id]
                shop_fee[row['trader_id']] = max(shop_fee.get(row['trader_id'], Decimal('0')), row['delivery_fee'])
            for offer, _quantity in offer_lines:                       # an offer may carry its own delivery terms (free, or another fee)
                row = product_rows[offer['product_id']]
                fee = row['delivery_fee'] if offer['delivery_fee'] is None else offer['delivery_fee']
                shop_fee[row['trader_id']] = max(shop_fee.get(row['trader_id'], Decimal('0')), fee)
            fee_to_charge = dict(shop_fee)
            total += sum(shop_fee.values(), Decimal('0.00'))

            hold_minutes = config.ORDER_HOLD_MINUTES
            if any(row['stock'] <= config.LOW_STOCK_LIMIT for row in product_rows.values()):
                hold_minutes = min(hold_minutes, config.LOW_STOCK_HOLD_MINUTES)    # nearly sold out: do not lock the stock for long
            order = con.execute(
                "INSERT INTO orders(buyer_id,total,status,shipping_name,shipping_phone,shipping_address,shipping_city,"
                "shipping_state,expires_at) VALUES(%s,%s,'Awaiting payment',%s,%s,%s,%s,%s, NOW() + %s::int * INTERVAL '1 minute') "
                "RETURNING id",
                (g.user['id'], total, ship['name'], ship['phone'], ship['address'], ship['city'], ship['state'],
                 hold_minutes)).fetchone()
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
    except CheckoutError as error:
        return jsonify(error=error.message), error.status
    except psycopg.Error:
        current_app.logger.exception('Checkout failed')
        return jsonify(error='We could not create the order. Please try again.'), 500

    try:
        url = payment_service.paystack_initialize(order['id'], reference, g.user['email'], total)
    except Exception:    # noqa: BLE001
        current_app.logger.exception('Paystack initialize failed')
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
    by_order = defaultdict(list)
    for item in items:
        by_order[item['order_id']].append(item)
    return jsonify([_order_dict(order, by_order[order['id']]) for order in orders])


# ----------------------------------------------------------------------------- payment confirmation
@bp.post('/api/orders/verify')
@require_login
def verify_order():
    """After Paystack sends the buyer back, ask Paystack if the payment really went through."""
    reference = str((json_body()).get('reference', '')).strip()
    match = ORDER_REF.match(reference)
    if not match or not config.PAYSTACK_SECRET_KEY:
        return jsonify(error='That payment reference is not valid.'), 400
    order_id = int(match.group(1))
    with db() as con:
        order = con.execute('SELECT id,status FROM orders WHERE id=%s AND buyer_id=%s', (order_id, g.user['id'])).fetchone()
    if not order:
        return jsonify(error='Order not found.'), 404
    try:
        data = payment_service.paystack_verify(reference)
    except Exception:    # noqa: BLE001
        current_app.logger.exception('Paystack verify failed')
        return jsonify(error='We could not reach the payment provider. Please check your orders again in a minute.'), 502

    if not data or data.get('status') != 'success':
        return jsonify(order_id=order_id, paid=False, status=order['status'],
                       message='Payment was not completed. You can pay again from My orders before the order expires.')
    status = order_service.settle_payment(order_id, reference, int(data.get('amount', 0)), data.get('currency'), current_app.logger)
    messages = {'Paid': 'Payment received. Thank you! The trader has been notified.',
                'Refund needed': 'Your payment arrived after the order expired and the items sold out. We will refund you.'}
    return jsonify(order_id=order_id, paid=status == 'Paid', status=status,
                   message=messages.get(status, 'We received your payment but could not confirm it yet. Please contact support.'))


@bp.post('/api/orders/<int:order_id>/pay')
@require_login
def pay_order(order_id):
    """Pay again for an unpaid order that is still being held."""
    if not config.PAYSTACK_SECRET_KEY:
        return jsonify(error='Online payment is not set up yet.'), 503
    reference = f'SMP-{order_id}-{secrets.token_hex(6)}'
    with db() as con:
        order = con.execute('SELECT id,total,status,expires_at FROM orders WHERE id=%s AND buyer_id=%s FOR UPDATE',
                            (order_id, g.user['id'])).fetchone()
        if not order:
            return jsonify(error='Order not found.'), 404
        expired = order['expires_at'] and order['expires_at'] < datetime.now(order['expires_at'].tzinfo)
        if order['status'] != 'Awaiting payment' or expired:
            return jsonify(error='This order can no longer be paid. Please place a new order.'), 409
        con.execute('UPDATE orders SET payment_reference=%s WHERE id=%s', (reference, order_id))
    try:
        url = payment_service.paystack_initialize(order_id, reference, g.user['email'], order['total'])
    except Exception:    # noqa: BLE001
        current_app.logger.exception('Paystack initialize failed')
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
                        current_app.logger
                    )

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
