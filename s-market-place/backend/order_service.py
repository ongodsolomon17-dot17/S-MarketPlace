"""Order rules that don't belong to a single web route: cancelling, expiring and settling payments."""
import chat_service
import config
import escrow_service
import feed
from database import db
from helpers import to_kobo


def cancel_unpaid_order(con, order_id, new_status):
    """Cancel one UNPAID order and put everything it reserved back on sale.

    Returns False if the order was no longer waiting for payment (nothing is changed then).
    Products get their stock back. Fast Finger deals get their quantity back, and a deal that had
    sold out by itself becomes available again (one the trader marked as sold stays sold).
    """
    done = con.execute("UPDATE orders SET status=%s WHERE id=%s AND status='Awaiting payment' RETURNING id",
                       (new_status, order_id)).fetchone()
    if not done:
        return False
    # Delivery for an order that was never paid: shipments are cancelled and any promo budget they reserved goes back.
    for ship in con.execute("SELECT promo_id, sponsor_platform_kobo FROM shipments WHERE order_id=%s AND promo_id IS NOT NULL AND sponsor_platform_kobo > 0 ORDER BY promo_id", (order_id,)).fetchall():
        con.execute('UPDATE delivery_promos SET spent_kobo = GREATEST(spent_kobo - %s, 0) WHERE id=%s', (ship['sponsor_platform_kobo'], ship['promo_id']))
    con.execute("UPDATE shipments SET status='cancelled', updated_at=NOW() WHERE order_id=%s AND status='pending'", (order_id,))
    # A negotiated price used by this order becomes usable again (if its 48 hours have not run out).
    con.execute("UPDATE chat_offers SET status = CASE WHEN expires_at > NOW() THEN 'accepted' ELSE 'withdrawn' END, order_id=NULL WHERE order_id=%s AND status='used'", (order_id,))
    # Always lock products first, then deals, each in id order, so two jobs can never wait on each other.
    for item in con.execute('SELECT product_id, quantity FROM order_items WHERE order_id=%s AND product_id IS NOT NULL ORDER BY product_id',
                            (order_id,)).fetchall():
        con.execute('UPDATE products SET stock = stock + %s WHERE id=%s', (item['quantity'], item['product_id']))
    for item in con.execute('SELECT deal_id, quantity FROM order_items WHERE order_id=%s AND deal_id IS NOT NULL ORDER BY deal_id',
                            (order_id,)).fetchall():
        con.execute('UPDATE flash_deals SET quantity = quantity + %s, '
                    'sold_at = CASE WHEN sold_by_trader THEN sold_at ELSE NULL END WHERE id=%s', (item['quantity'], item['deal_id']))
    return True


def release_expired_orders(con):
    """Cancel every unpaid order whose hold time has run out, returning its stock."""
    rows = con.execute(
        "SELECT id FROM orders WHERE status='Awaiting payment' AND expires_at IS NOT NULL AND expires_at < NOW() "
        "ORDER BY id LIMIT 50 FOR UPDATE SKIP LOCKED").fetchall()
    for row in rows:
        cancel_unpaid_order(con, row['id'], 'Expired')


def log_payment_event(source, event, reference='', order_id=None, result='', provider='paystack'):
    """One line per payment signal (webhook or buyer return) so admins can see that payments are arriving."""
    try:
        with db() as con:
            con.execute('INSERT INTO payment_events(provider,source,event,reference,order_id,result) VALUES(%s,%s,%s,%s,%s,%s)',
                        (provider, source, str(event)[:60], str(reference)[:120], order_id, str(result)[:40]))
            con.execute("DELETE FROM payment_events WHERE at < NOW() - INTERVAL '90 days'")
    except Exception:    # noqa: BLE001 - logging must never break a payment
        pass


def settle_payment(order_id, reference, paid_kobo, currency, logger, source='verify'):
    result = _settle_payment(order_id, reference, paid_kobo, currency, logger)
    log_payment_event(source, 'charge.success', reference, order_id, result or 'no such order')
    return result


def _settle_payment(order_id, reference, paid_kobo, currency, logger):
    """Mark an order paid after Paystack confirmed the payment.

    Safe to call many times (the webhook and the buyer's browser both call it).
    Returns the resulting status: 'Paid', 'Refund needed', 'Amount mismatch', or None if no such order.
    """
    with db() as con:
        order = con.execute('SELECT * FROM orders WHERE id=%s FOR UPDATE', (order_id,)).fetchone()
        if not order:
            return None
        if order['status'] in ('Paid', 'Refund needed'):
            if reference != order['payment_reference']:  # a SECOND successful payment: someone must refund it
                _flag_extra_payment(con, order_id, reference, logger)
            return order['status']                       # already handled

        # Never accept less money than the order total, or a different currency.
        if order.get('charge_minor') is not None:         # cross-border or non-naira: compare in the buyer's currency
            wrong = currency != order['buyer_currency'] or paid_kobo < order['charge_minor']
        else:
            wrong = currency != 'NGN' or paid_kobo < to_kobo(order['total'])
        if wrong:
            logger.error('Payment amount mismatch on order %s: paid %s %s, expected %s',
                         order_id, paid_kobo, currency, order['total'])
            return 'Amount mismatch'

        status = 'Paid'
        if order['status'] != 'Awaiting payment':
            # The buyer paid AFTER the hold expired and everything was put back on sale.
            # Try to take it again; if something has sold out meanwhile, flag the order for a refund.
            if not take_reserved_items_again(con, order_id):
                status = 'Refund needed'

        con.execute('UPDATE orders SET status=%s, paid_at=NOW(), payment_reference=%s WHERE id=%s', (status, reference, order_id))
        if status == 'Paid':
            escrow_service.hold_order_in_escrow(con, order_id)   # the money is secured; traders are told
            feed.record_purchases(con, order_id)          # buying is the strongest hint for the "For you" feed
            _tell_chats(con, order_id, order['buyer_id'])
            if order.get('cb_delivery_minor') or (order.get('buyer_country') and order['currency'] != order['buyer_currency']):
                _tell_corridor_admins(con, order)
        return status


def _flag_extra_payment(con, order_id, reference, logger):
    """Tell the admins (once per payment reference) that an already-paid order was paid again."""
    body = f'Order #{order_id} was already paid, then payment {reference} also succeeded. Check Paystack and refund it.'
    if con.execute('SELECT 1 FROM notifications WHERE body=%s LIMIT 1', (body,)).fetchone():
        return
    logger.error(body)
    escrow_service.notify_admins(con, 'Possible double payment', body, 'admin')


def _tell_chats(con, order_id, buyer_id):
    """Put the paid order into the buyer's chat with each trader (a chat about the product becomes the order's chat)."""
    try:
        with con.transaction():
            for line in con.execute('SELECT id, trader_id, product_id, product_name, quantity FROM order_items WHERE order_id=%s ORDER BY id', (order_id,)).fetchall():
                if line['product_id']:
                    con.execute("""UPDATE chat_conversations SET order_item_id=%s
                                   WHERE kind='direct' AND buyer_id=%s AND trader_id=%s AND product_id=%s
                                     AND NOT EXISTS (SELECT 1 FROM chat_conversations WHERE order_item_id=%s)""", (line['id'], buyer_id, line['trader_id'], line['product_id'], line['id']))
                chat_service.order_item_event(con, line['id'], f"Payment received for order #{order_id}: {line['product_name']} × {line['quantity']}. The money is held safely in escrow until delivery is confirmed.")
            for offer in con.execute('SELECT conversation_id, amount FROM chat_offers WHERE order_id=%s', (order_id,)).fetchall():
                chat_service.post_message(con, offer['conversation_id'], None, 'system', f"Order #{order_id} was paid at the agreed price.")
    except Exception:    # noqa: BLE001  (a chat problem must never undo a payment)
        import logging
        logging.getLogger(__name__).exception('Chat update after payment failed')


def take_reserved_items_again(con, order_id):
    """Re-reserve every line of an order whose hold had expired. All-or-nothing: returns True if it worked.

    Products need enough stock. A Fast Finger deal needs enough quantity left and must not have been
    marked "sold" by its trader. (Locks are taken in the same order as everywhere else: products, then deals.)
    """
    products = con.execute('SELECT product_id, quantity FROM order_items WHERE order_id=%s AND product_id IS NOT NULL ORDER BY product_id',
                           (order_id,)).fetchall()
    deals = con.execute('SELECT deal_id, quantity FROM order_items WHERE order_id=%s AND deal_id IS NOT NULL ORDER BY deal_id',
                        (order_id,)).fetchall()
    # Order lines whose deal was already deleted (deal_id became NULL) can't be re-reserved.
    lost_deal_lines = con.execute('SELECT 1 FROM order_items WHERE order_id=%s AND product_id IS NULL AND deal_id IS NULL LIMIT 1',
                                  (order_id,)).fetchone()
    if lost_deal_lines:
        return False

    enough = True
    for item in products:
        stock = con.execute('SELECT stock FROM products WHERE id=%s FOR UPDATE', (item['product_id'],)).fetchone()
        if not stock or stock['stock'] < item['quantity']:
            enough = False
    for item in deals:
        deal = con.execute('SELECT quantity, sold_by_trader, sold_at FROM flash_deals WHERE id=%s FOR UPDATE', (item['deal_id'],)).fetchone()
        if not deal or deal['quantity'] < item['quantity'] or (deal['sold_by_trader'] and deal['sold_at'] is not None):
            enough = False
    if not enough:
        return False

    for item in products:
        con.execute('UPDATE products SET stock = stock - %s WHERE id=%s', (item['quantity'], item['product_id']))
    for item in deals:
        con.execute('UPDATE flash_deals SET quantity = quantity - %s, '
                    'sold_at = CASE WHEN quantity - %s <= 0 THEN COALESCE(sold_at, NOW()) ELSE sold_at END WHERE id=%s',
                    (item['quantity'], item['quantity'], item['deal_id']))
    return True


def _tell_corridor_admins(con, order):
    """A cross-border order was paid: the destination country's staff arrange the parcel pickup and delivery."""
    body = f"Cross-border order #{order['id']} was paid. Arrange pickup from the seller's pickup address and delivery into {str(order['buyer_country']).upper()}."
    ids = {r['user_id'] for r in con.execute("SELECT user_id FROM staff_members WHERE status='active' AND country=%s", (order['buyer_country'],)).fetchall()}
    for uid in ids:
        escrow_service.notify(con, uid, 'Cross-border order paid', body, '')
