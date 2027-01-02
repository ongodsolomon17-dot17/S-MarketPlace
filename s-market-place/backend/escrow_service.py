"""Escrow: keeping a buyer's money safe until the item is delivered.

HOW THE MONEY MOVES
  1. The buyer pays. Paystack puts the money in the marketplace's own Paystack account. That money is
     "in escrow": it is NOT the trader's yet. Here we record, for every order line, how much of it will
     belong to the trader (the sale minus the marketplace's commission) and mark the line "held".
  2. The trader is notified: "payment received, you will be credited when the buyer confirms delivery".
  3. The buyer receives the item, scans the package QR and taps "Received"  ->  the line is "released":
     the trader's share becomes part of their AVAILABLE balance.
     If instead the buyer reports a problem, the line is "disputed" (the money stays on hold) until the
     admin decides: release it to the trader, or refund the buyer.
  4. A trader asks for a payout of their available balance, and the admin pays it to their bank account.

A line's escrow_status:   unpaid -> held -> released
                                     held -> disputed -> released | refunded

Balances are never stored; they are always added up from the order lines and payouts, so they cannot drift.
"""
from decimal import Decimal, ROUND_HALF_UP

import chat_service
import config


def money(amount, symbol='₦'):
    """GH₵1,200.00 (used inside notification messages for any country)."""
    return f'{symbol}{Decimal(amount):,.2f}'


def naira(amount):
    """₦12,500.00 (used inside notification messages)."""
    return f'₦{Decimal(amount):,.2f}'


def split_amount(line_total):
    """Split a sale into (marketplace commission, trader's share). Both are rounded to kobo and add up exactly."""
    commission = (Decimal(line_total) * config.COMMISSION_PERCENT / 100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return commission, Decimal(line_total) - commission


# ---------------------------------------------------------------------------- notifications
def notify(con, user_id, title, body='', link=''):
    """Leave an in-app message for someone (shown in their Notifications list)."""
    con.execute('INSERT INTO notifications(user_id, title, body, link) VALUES(%s,%s,%s,%s)', (user_id, title, body, link))


def notify_admins(con, title, body='', link=''):
    """Tell every admin (accounts listed in ADMIN_USER_IDS) about something that needs them."""
    import staff_service
    for admin_id in staff_service.admin_ids(con):
        con.execute('INSERT INTO notifications(user_id, title, body, link) SELECT id,%s,%s,%s FROM users WHERE id=%s',
                    (title, body, link, admin_id))


# ---------------------------------------------------------------------------- the money moves
def hold_order_in_escrow(con, order_id):
    """The order was just paid: put every line in escrow and tell each trader their money is secured."""
    lines = con.execute('SELECT id, trader_id, product_name, quantity, unit_price, delivery_fee FROM order_items WHERE order_id=%s ORDER BY id',
                        (order_id,)).fetchall()
    per_trader = {}
    for line in lines:
        commission, seller_amount = split_amount(line['unit_price'] * line['quantity'])
        seller_amount += line['delivery_fee']                      # the delivery fee goes to the trader in full
        con.execute("UPDATE order_items SET escrow_status='held', commission=%s, seller_amount=%s WHERE id=%s",
                    (commission, seller_amount, line['id']))
        entry = per_trader.setdefault(line['trader_id'], {'amount': Decimal('0'), 'names': []})
        entry['amount'] += seller_amount
        entry['names'].append(f"{line['product_name']} × {line['quantity']}")
    # Dynamic delivery: the platform books the courier, so the buyer's delivery fee is NOT trader income. If the trader sponsors part of
    # it, that part is taken from this trader's own lines only (never beyond what they would be paid for them).
    for shipment in con.execute("SELECT id, trader_id, sponsor_trader_kobo FROM shipments WHERE order_id=%s AND sponsor_trader_kobo > 0 ORDER BY id", (order_id,)).fetchall():
        owed = Decimal(shipment['sponsor_trader_kobo']) / 100
        for line in con.execute("SELECT id, seller_amount FROM order_items WHERE order_id=%s AND trader_id=%s ORDER BY id", (order_id, shipment['trader_id'])).fetchall():
            take = min(owed, line['seller_amount'])
            if take > 0:
                con.execute('UPDATE order_items SET seller_amount = seller_amount - %s WHERE id=%s', (take, line['id']))
                per_trader[shipment['trader_id']]['amount'] -= take
                owed -= take
            if owed <= 0:
                break
    con.execute("UPDATE shipments SET status='awaiting_pickup', updated_at=NOW() WHERE order_id=%s AND status='pending'", (order_id,))
    for trader_id, entry in per_trader.items():
        if trader_id is not None:
            notify(con, trader_id, 'Payment received: held in escrow',
                   f"{naira(entry['amount'])} for {', '.join(entry['names'])} (order #{order_id}) is secured in escrow. "
                   'You will be credited as soon as the buyer confirms delivery without a dispute.', 'trader-dashboard')


def release_item(con, item_id):
    """Pay the trader: move one line's money from escrow to their available balance. Returns True if it moved."""
    line = con.execute(
        """UPDATE order_items SET escrow_status='released', released_at=NOW(), fulfilment_status='Delivered',
                  delivered_at=COALESCE(delivered_at, NOW())
           WHERE id=%s AND escrow_status IN ('held','disputed')
           RETURNING trader_id, product_name, seller_amount, order_id""", (item_id,)).fetchone()
    if not line:
        return False
    notify(con, line['trader_id'], 'You have been credited',
           f"{naira(line['seller_amount'])} for {line['product_name']} (order #{line['order_id']}) is now in your available balance.",
           'trader-dashboard')
    chat_service.safe_order_event(con, item_id, 'Delivery confirmed. The payment has been released to the trader.')
    return True


def refund_item(con, item_id):
    """The admin sided with the buyer: the trader is NOT paid for this line. Returns True if it changed."""
    line = con.execute(
        "UPDATE order_items SET escrow_status='refunded' WHERE id=%s AND escrow_status='disputed' "
        "RETURNING trader_id, product_name, order_id, delivery_fee", (item_id,)).fetchone()
    if not line:
        return False
    # Delivery-fee rule: the fee belongs to the shop for as long as the shop still has another line in this order
    # that is not refunded. It then moves to that line. Only when every line of the shop is refunded does the
    # buyer get the delivery fee back too (it stays on the last refunded line, see refund_due()).
    if line['delivery_fee'] and line['delivery_fee'] > 0:
        other = con.execute(
            """SELECT id FROM order_items WHERE order_id=%s AND trader_id=%s AND id<>%s AND escrow_status<>'refunded'
               ORDER BY id LIMIT 1 FOR UPDATE""", (line['order_id'], line['trader_id'], item_id)).fetchone()
        if other:
            con.execute('UPDATE order_items SET delivery_fee=0, seller_amount=GREATEST(seller_amount - %s, 0) WHERE id=%s', (line['delivery_fee'], item_id))
            con.execute('UPDATE order_items SET delivery_fee=delivery_fee + %s, seller_amount=seller_amount + %s WHERE id=%s',
                        (line['delivery_fee'], line['delivery_fee'], other['id']))
    notify(con, line['trader_id'], 'Dispute resolved: buyer refunded',
           f"The dispute for {line['product_name']} (order #{line['order_id']}) was decided in the buyer's favour.", 'trader-dashboard')
    chat_service.safe_order_event(con, item_id, 'The dispute was decided in the buyer\'s favour. The buyer is refunded.')
    return True


def refund_due(con, item_id):
    """What the buyer should be refunded for a refunded line: the goods, plus the delivery fee only when
    no other line of that shop in the order is still being paid."""
    row = con.execute('SELECT order_id, trader_id, unit_price * quantity + delivery_fee AS due FROM order_items WHERE id=%s', (item_id,)).fetchone()
    if not row:
        return Decimal('0')
    due = row['due']
    # Dynamic delivery is not stored on the lines: the buyer gets that shipment's fee back only when every line of the shop is refunded.
    still_paid = con.execute("SELECT 1 FROM order_items WHERE order_id=%s AND trader_id=%s AND id<>%s AND escrow_status<>'refunded' LIMIT 1",
                             (row['order_id'], row['trader_id'], item_id)).fetchone()
    if not still_paid:
        ship = con.execute("SELECT buyer_fee_kobo FROM shipments WHERE order_id=%s AND trader_id=%s AND pricing_mode='dynamic'", (row['order_id'], row['trader_id'])).fetchone()
        if ship:
            due += Decimal(ship['buyer_fee_kobo']) / 100
    return due


def auto_release(con):
    """Safety net (AUTO_RELEASE_DAYS): pay traders for items marked Delivered long ago and never disputed.
    A few days before that, buyer and trader both get a reminder so nobody is surprised."""
    if config.AUTO_RELEASE_DAYS <= 0:
        return 0
    days = int(config.AUTO_RELEASE_DAYS)
    warn = max(1, min(int(config.AUTO_RELEASE_WARN_DAYS), days - 1)) if days > 1 else 0
    if warn:
        soon = con.execute(
            f"""SELECT oi.id, oi.trader_id, o.buyer_id, oi.product_name FROM order_items oi JOIN orders o ON o.id = oi.order_id
                WHERE oi.escrow_status='held' AND oi.release_warned_at IS NULL AND (oi.hold_until IS NULL OR oi.hold_until < NOW())
                  AND oi.delivered_at < NOW() - INTERVAL '{warn} days' AND oi.delivered_at >= NOW() - INTERVAL '{days} days'
                ORDER BY oi.id LIMIT 100 FOR UPDATE OF oi SKIP LOCKED""").fetchall()
        for line in soon:
            left = days - warn
            notify(con, line['buyer_id'], 'Confirm your delivery',
                   f"{line['product_name']}: payment goes to the seller in {left} day(s) unless you confirm it or raise a dispute.", 'orders')
            notify(con, line['trader_id'], 'Payment release coming up',
                   f"{line['product_name']} will be released to you automatically in {left} day(s) if there is no dispute.", 'orders')
            con.execute('UPDATE order_items SET release_warned_at = NOW() WHERE id = %s', (line['id'],))
    due = con.execute(
        f"""SELECT id FROM order_items WHERE escrow_status='held' AND delivered_at < NOW() - INTERVAL '{days} days' AND (hold_until IS NULL OR hold_until < NOW())
            ORDER BY id LIMIT 50 FOR UPDATE SKIP LOCKED""").fetchall()
    return sum(1 for line in due if release_item(con, line['id']))


# ---------------------------------------------------------------------------- balances
def trader_balances(con, trader_id):
    """What a trader's money looks like right now (all values are Decimals)."""
    sales = con.execute(
        """SELECT COALESCE(SUM(seller_amount) FILTER (WHERE escrow_status = 'held'), 0)     AS in_escrow,
                  COALESCE(SUM(seller_amount) FILTER (WHERE escrow_status = 'disputed'), 0) AS disputed,
                  COALESCE(SUM(seller_amount) FILTER (WHERE escrow_status = 'released'), 0) AS released
           FROM order_items WHERE trader_id = %s""", (trader_id,)).fetchone()
    payouts = con.execute(
        """SELECT COALESCE(SUM(amount) FILTER (WHERE status = 'paid'), 0)      AS paid_out,
                  COALESCE(SUM(amount) FILTER (WHERE status IN ('requested','processing')), 0) AS requested
           FROM payouts WHERE trader_id = %s""", (trader_id,)).fetchone()
    return {
        'in_escrow': sales['in_escrow'],
        'disputed': sales['disputed'],
        'available': sales['released'] - payouts['paid_out'] - payouts['requested'],   # released and not yet paid or requested
        'requested': payouts['requested'],
        'paid_out': payouts['paid_out'],
    }
