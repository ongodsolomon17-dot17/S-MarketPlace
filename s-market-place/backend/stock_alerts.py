"""Low-stock warnings for traders and "back in stock" messages for shoppers who asked for them."""
import config
from escrow_service import notify

LOW_STOCK_NOTICE = 3          # a trader is warned when a product drops to this many (or fewer)


def after_sale(con, product_id):
    """Call after stock went down: warn the trader once when it is nearly gone."""
    row = con.execute('SELECT p.id, p.name, p.stock, p.trader_id, p.low_stock_notified, u.stock_alerts FROM products p JOIN users u ON u.id = p.trader_id '
                      'WHERE p.id=%s', (product_id,)).fetchone()
    if not row or row['low_stock_notified'] or row['stock'] > LOW_STOCK_NOTICE:
        return
    con.execute('UPDATE products SET low_stock_notified = TRUE WHERE id=%s', (product_id,))
    if row['stock_alerts']:
        what = 'is sold out' if row['stock'] <= 0 else f"has only {row['stock']} left"
        notify(con, row['trader_id'], 'Low stock', f"{row['name']} {what}. Restock it so you do not miss sales.", 'trader-dashboard')


def after_restock(con, product_id, old_stock):
    """Call after a trader changed stock: reset the low-stock flag and tell waiting shoppers when it is back."""
    row = con.execute('SELECT id, name, stock, is_active FROM products WHERE id=%s', (product_id,)).fetchone()
    if not row:
        return 0
    if row['stock'] > LOW_STOCK_NOTICE:
        con.execute('UPDATE products SET low_stock_notified = FALSE WHERE id=%s', (product_id,))
    if old_stock <= 0 < row['stock'] and row['is_active']:
        waiting = con.execute(
            """DELETE FROM stock_alerts a USING users u WHERE a.product_id=%s AND u.id = a.user_id
               RETURNING a.user_id, u.stock_alerts""", (product_id,)).fetchall()
        for w in waiting:
            if w['stock_alerts']:
                notify(con, w['user_id'], 'Back in stock', f"{row['name']} is available again.", 'home')
        return len(waiting)
    return 0


PRICE_ALERT_COOLDOWN_HOURS = 24
PRICE_ALERT_MAX_PEOPLE = 500


def after_price_change(con, product_id, old_price):
    """Call after a trader changed a price. When it went DOWN, tell the shoppers who liked the product (once a day at most)."""
    row = con.execute('SELECT id, name, price, trader_id, is_active, price_alert_at FROM products WHERE id=%s AND deleted_at IS NULL', (product_id,)).fetchone()
    if not row or not row['is_active'] or old_price is None or row['price'] >= old_price:
        return 0
    recent = con.execute("SELECT 1 FROM products WHERE id=%s AND price_alert_at > NOW() - make_interval(hours => %s)",
                         (product_id, PRICE_ALERT_COOLDOWN_HOURS)).fetchone()
    if recent:
        return 0
    fans = con.execute(
        """SELECT u.id FROM product_likes l JOIN users u ON u.id = l.user_id
           WHERE l.product_id=%s AND u.id <> %s AND u.price_alerts ORDER BY l.created_at DESC LIMIT %s""",
        (product_id, row['trader_id'], PRICE_ALERT_MAX_PEOPLE)).fetchall()
    for fan in fans:
        notify(con, fan['id'], 'Price drop on a product you liked',
               f"{row['name']} dropped from ₦{old_price:,.2f} to ₦{row['price']:,.2f}.", 'home')
    con.execute('UPDATE products SET price_alert_at=NOW() WHERE id=%s', (product_id,))
    return len(fans)
