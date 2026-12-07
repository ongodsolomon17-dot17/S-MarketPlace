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
