"""v9.3 tools: CSV exports, shop statistics, bulk product tools, saved addresses, stock alerts,
notification settings and product reports."""
import csv
import io
from decimal import Decimal, InvalidOperation

from flask import Blueprint, Response, g, jsonify, request

import escrow_service
import stock_alerts
from auth import require_login, require_role
from database import db
from helpers import TOO_MANY_MESSAGE, int_arg, json_body, too_many_requests
from shipping.location_rules import clean_location

bp = Blueprint('growth', __name__)


# ----------------------------------------------------------------------------- CSV helpers
def _safe_cell(value):
    """Stop spreadsheet formulas: a cell that starts with = + - @ is prefixed with an apostrophe."""
    text = '' if value is None else str(value)
    return "'" + text if text[:1] in ('=', '+', '-', '@') else text


def _csv_response(filename, header, rows):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_safe_cell(v) for v in row])
    return Response('﻿' + out.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="{filename}"', 'Cache-Control': 'no-store'})


def _date_args():
    """?from=YYYY-MM-DD&to=YYYY-MM-DD (both optional) -> SQL pieces for a created/paid date column."""
    import re
    out = {}
    for key in ('from', 'to'):
        value = request.args.get(key, '')
        out[key] = value if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value) else None
    return out


@bp.get('/api/trader/orders/export.csv')
@require_role('trader')
def export_trader_orders():
    dates = _date_args()
    status = request.args.get('status', '')
    sql = """SELECT o.id, o.paid_at, oi.product_name, oi.quantity, oi.unit_price, oi.delivery_fee, oi.seller_amount,
                    oi.fulfilment_status, oi.escrow_status, o.shipping_name, o.shipping_city, o.shipping_state
             FROM order_items oi JOIN orders o ON o.id = oi.order_id
             WHERE oi.trader_id=%s AND o.status='Paid'"""
    args = [g.user['id']]
    if dates['from']:
        sql += ' AND o.paid_at >= %s::date'; args.append(dates['from'])
    if dates['to']:
        sql += " AND o.paid_at < %s::date + INTERVAL '1 day'"; args.append(dates['to'])
    if status in ('Pending', 'Processing', 'Shipped', 'Delivered'):
        sql += ' AND oi.fulfilment_status=%s'; args.append(status)
    with db() as con:
        rows = con.execute(sql + ' ORDER BY o.paid_at DESC, oi.id DESC LIMIT 20000', args).fetchall()
    return _csv_response('stech-mart-orders.csv',
                         ['Order', 'Paid at', 'Product', 'Qty', 'Unit price', 'Delivery fee', 'You earn', 'Delivery status', 'Money status', 'Buyer', 'City', 'State'],
                         [[r['id'], r['paid_at'], r['product_name'], r['quantity'], r['unit_price'], r['delivery_fee'], r['seller_amount'],
                           r['fulfilment_status'], r['escrow_status'], r['shipping_name'], r['shipping_city'], r['shipping_state']] for r in rows])


@bp.get('/api/trader/payouts/export.csv')
@require_role('trader')
def export_trader_payouts():
    dates = _date_args()
    sql, args = 'SELECT id, created_at, amount, status, bank_name, account_number, reference FROM payouts WHERE trader_id=%s', [g.user['id']]
    if dates['from']:
        sql += ' AND created_at >= %s::date'; args.append(dates['from'])
    if dates['to']:
        sql += " AND created_at < %s::date + INTERVAL '1 day'"; args.append(dates['to'])
    with db() as con:
        rows = con.execute(sql + ' ORDER BY id DESC LIMIT 20000', args).fetchall()
    return _csv_response('stech-mart-payouts.csv', ['Payout', 'Requested', 'Amount', 'Status', 'Bank', 'Account', 'Reference'],
                         [[r['id'], r['created_at'], r['amount'], r['status'], r['bank_name'], '****' + r['account_number'][-4:], r['reference']] for r in rows])


@bp.get('/api/orders/export.csv')
@require_login
def export_buyer_orders():
    dates = _date_args()
    sql = """SELECT o.id, o.created_at, o.status, oi.product_name, oi.quantity, oi.unit_price, oi.delivery_fee, oi.fulfilment_status
             FROM orders o JOIN order_items oi ON oi.order_id = o.id WHERE o.buyer_id=%s"""
    args = [g.user['id']]
    if dates['from']:
        sql += ' AND o.created_at >= %s::date'; args.append(dates['from'])
    if dates['to']:
        sql += " AND o.created_at < %s::date + INTERVAL '1 day'"; args.append(dates['to'])
    with db() as con:
        rows = con.execute(sql + ' ORDER BY o.id DESC, oi.id LIMIT 20000', args).fetchall()
    return _csv_response('my-stech-mart-orders.csv', ['Order', 'Placed', 'Order status', 'Product', 'Qty', 'Unit price', 'Delivery fee', 'Delivery status'],
                         [[r['id'], r['created_at'], r['status'], r['product_name'], r['quantity'], r['unit_price'], r['delivery_fee'], r['fulfilment_status']] for r in rows])


# ----------------------------------------------------------------------------- shop statistics
@bp.get('/api/trader/stats')
@require_role('trader')
def trader_stats():
    """Sales per day for the last 7, 30 or 90 days, plus the best-selling products."""
    days = int_arg('days', 30, 1, 365)
    with db() as con:
        daily = con.execute(
            """SELECT d::date AS day, COALESCE(SUM(oi.unit_price * oi.quantity), 0) AS revenue, COUNT(oi.id) AS lines
               FROM generate_series(CURRENT_DATE - (%s::int - 1), CURRENT_DATE, '1 day') d
               LEFT JOIN orders o ON o.status='Paid' AND o.paid_at::date = d::date
               LEFT JOIN order_items oi ON oi.order_id = o.id AND oi.trader_id = %s AND oi.escrow_status <> 'refunded'
               GROUP BY d ORDER BY d""", (days, g.user['id'])).fetchall()
        top = con.execute(
            """SELECT oi.product_name, SUM(oi.quantity)::int AS sold, SUM(oi.unit_price * oi.quantity) AS revenue
               FROM order_items oi JOIN orders o ON o.id = oi.order_id
               WHERE oi.trader_id=%s AND o.status='Paid' AND oi.escrow_status <> 'refunded' AND o.paid_at >= CURRENT_DATE - %s::int
               GROUP BY oi.product_name ORDER BY revenue DESC LIMIT 5""", (g.user['id'], days)).fetchall()
    return jsonify(days=days, daily=[{'day': r['day'].isoformat(), 'revenue': float(r['revenue']), 'lines': r['lines']} for r in daily],
                   top=[{'name': r['product_name'], 'sold': r['sold'], 'revenue': float(r['revenue'])} for r in top],
                   total=float(sum(r['revenue'] for r in daily)))


# ----------------------------------------------------------------------------- bulk product tools
@bp.post('/api/trader/products/bulk')
@require_role('trader')
def bulk_products():
    """One action on up to 100 of the trader's own products: hide, show, restock, price or duplicate."""
    data = json_body()
    action = str(data.get('action', ''))
    ids = data.get('ids')
    if not isinstance(ids, list) or not 1 <= len(ids) <= 100 or not all(isinstance(i, int) for i in ids):
        return jsonify(error='Choose between 1 and 100 products.'), 400
    if action not in ('hide', 'show', 'restock', 'price', 'duplicate', 'weight'):
        return jsonify(error='Unknown action.'), 400
    value = None
    if action in ('restock', 'price', 'weight'):
        try:
            value = Decimal(str(data.get('value')))
        except (InvalidOperation, TypeError):
            return jsonify(error='Enter a number.'), 400
        if action == 'restock' and not (value == value.to_integral_value() and 0 <= value <= 1000000):
            return jsonify(error='Stock must be a whole number from 0 to 1,000,000.'), 400
        if action == 'price' and not (Decimal('1') <= value <= Decimal('100000000')):
            return jsonify(error='Enter a price between 1 and 100,000,000.'), 400
        if action == 'weight' and not (Decimal('0.001') <= value <= Decimal('1000')):
            return jsonify(error='Enter a shipping weight between 0.001 and 1000 kg.'), 400
    with db() as con:
        rows = con.execute('SELECT * FROM products WHERE id = ANY(%s) AND trader_id=%s AND deleted_at IS NULL FOR UPDATE', (ids, g.user['id'])).fetchall()
        changed = 0
        for row in rows:
            if action in ('hide', 'show'):
                con.execute('UPDATE products SET is_paused=%s, is_active=%s WHERE id=%s', (action == 'hide', action == 'show', row['id']))
            elif action == 'restock':
                con.execute('UPDATE products SET stock=%s WHERE id=%s', (int(value), row['id']))
                stock_alerts.after_restock(con, row['id'], row['stock'])
            elif action == 'price':
                if row['original_price'] is not None and row['original_price'] <= value:
                    continue                                   # the old "was" price would no longer be higher: skip, never break the slash rule
                con.execute('UPDATE products SET price=%s WHERE id=%s', (value, row['id']))
                stock_alerts.after_price_change(con, row['id'], row['price'])
            elif action == 'weight':
                con.execute('UPDATE products SET ship_weight_kg=%s WHERE id=%s', (value.quantize(Decimal('0.001')), row['id']))
            elif action == 'duplicate':
                con.execute(
                    """INSERT INTO products(trader_id,name,price,original_price,category,description,image,stock,show_quantity,extra_images,delivery_fee,is_paused,is_active,
                                             ship_weight_kg,ship_length_cm,ship_width_cm,ship_height_cm,units_per_package)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE,FALSE,%s,%s,%s,%s,%s)""",
                    (row['trader_id'], (row['name'] + ' (copy)')[:120], row['price'], row['original_price'], row['category'], row['description'],
                     row['image'], row['stock'], row['show_quantity'], row['extra_images'], row['delivery_fee'],
                     row['ship_weight_kg'], row['ship_length_cm'], row['ship_width_cm'], row['ship_height_cm'], row['units_per_package']))
            changed += 1
    note = {'duplicate': ' Copies are paused: open each one to check it, then resume it.'}.get(action, '')
    return jsonify(message=f'{changed} product(s) updated.' + note, changed=changed, skipped=len(rows) - changed)


# ----------------------------------------------------------------------------- saved addresses
ADDRESS_COLUMNS = 'id, label, name, phone, address, area, city, state, country, landmark, latitude, longitude, place_id, geo_source, is_default'


def _clean_address(data):
    """Contact details + a location (coordinates are optional here; the delivery quote asks for them when needed)."""
    loc, error = clean_location(data, require_coords=False)
    if error:
        return None, error
    name, phone = str(data.get('name', '')).strip(), str(data.get('phone', '')).strip()
    if not (1 <= len(name) <= 120) or not (6 <= len(phone) <= 30):
        return None, 'Please fill in a name and a phone number.'
    loc.update(name=name, phone=phone, label=str(data.get('label', '')).strip()[:40])
    return loc, None


@bp.get('/api/account/addresses')
@require_login
def list_addresses():
    with db() as con:
        rows = con.execute(f'SELECT {ADDRESS_COLUMNS} FROM saved_addresses WHERE user_id=%s ORDER BY is_default DESC, id DESC', (g.user['id'],)).fetchall()
    return jsonify(addresses=[dict(r) for r in rows])


@bp.post('/api/account/addresses')
@require_login
def add_address():
    data = json_body()
    clean, error = _clean_address(data)
    if error:
        return jsonify(error=error), 400
    with db() as con:
        if con.execute('SELECT COUNT(*) AS n FROM saved_addresses WHERE user_id=%s', (g.user['id'],)).fetchone()['n'] >= 10:
            return jsonify(error='You can save up to 10 addresses. Remove one first.'), 400
        first = con.execute('SELECT 1 FROM saved_addresses WHERE user_id=%s', (g.user['id'],)).fetchone() is None
        make_default = bool(data.get('is_default')) or first
        if make_default:
            con.execute('UPDATE saved_addresses SET is_default=FALSE WHERE user_id=%s', (g.user['id'],))
        row = con.execute(
            """INSERT INTO saved_addresses(user_id,label,name,phone,address,area,city,state,country,landmark,latitude,longitude,place_id,geo_source,is_default)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (g.user['id'], clean['label'], clean['name'], clean['phone'], clean['address'], clean['area'], clean['city'], clean['state'], clean['country'],
             clean['landmark'], clean['latitude'], clean['longitude'], clean['place_id'], clean['geo_source'], make_default)).fetchone()
    return jsonify(message='Address saved.', id=row['id'])


@bp.put('/api/account/addresses/<int:address_id>')
@require_login
def update_address(address_id):
    """Edit a saved address (for example after moving the pin). Orders already placed keep the address they were paid with."""
    clean, error = _clean_address(json_body())
    if error:
        return jsonify(error=error), 400
    with db() as con:
        row = con.execute(
            """UPDATE saved_addresses SET label=%s,name=%s,phone=%s,address=%s,area=%s,city=%s,state=%s,country=%s,landmark=%s,
                      latitude=%s,longitude=%s,place_id=%s,geo_source=%s WHERE id=%s AND user_id=%s RETURNING id""",
            (clean['label'], clean['name'], clean['phone'], clean['address'], clean['area'], clean['city'], clean['state'], clean['country'], clean['landmark'],
             clean['latitude'], clean['longitude'], clean['place_id'], clean['geo_source'], address_id, g.user['id'])).fetchone()
        if not row:
            return jsonify(error='Address not found.'), 404
    return jsonify(message='Address updated.')


@bp.delete('/api/account/addresses/<int:address_id>')
@require_login
def delete_address(address_id):
    with db() as con:
        gone = con.execute('DELETE FROM saved_addresses WHERE id=%s AND user_id=%s RETURNING is_default', (address_id, g.user['id'])).fetchone()
        if not gone:
            return jsonify(error='Address not found.'), 404
        if gone['is_default']:
            con.execute('UPDATE saved_addresses SET is_default=TRUE WHERE id=(SELECT id FROM saved_addresses WHERE user_id=%s ORDER BY id DESC LIMIT 1)', (g.user['id'],))
    return jsonify(message='Address removed.')


@bp.post('/api/account/addresses/<int:address_id>/default')
@require_login
def default_address(address_id):
    with db() as con:
        if not con.execute('SELECT 1 FROM saved_addresses WHERE id=%s AND user_id=%s', (address_id, g.user['id'])).fetchone():
            return jsonify(error='Address not found.'), 404
        con.execute('UPDATE saved_addresses SET is_default = (id=%s) WHERE user_id=%s', (address_id, g.user['id']))
    return jsonify(message='Default address updated.')


# ----------------------------------------------------------------------------- notification settings
@bp.get('/api/account/notification-settings')
@require_login
def get_notification_settings():
    with db() as con:
        row = con.execute('SELECT email_updates, stock_alerts, price_alerts FROM users WHERE id=%s', (g.user['id'],)).fetchone()
    return jsonify(email_updates=row['email_updates'], stock_alerts=row['stock_alerts'], price_alerts=row['price_alerts'])


@bp.put('/api/account/notification-settings')
@require_login
def save_notification_settings():
    data = json_body()
    updates = {k: data[k] for k in ('email_updates', 'stock_alerts', 'price_alerts') if isinstance(data.get(k), bool)}
    if not updates:
        return jsonify(error='Nothing to change.'), 400
    with db() as con:
        con.execute('UPDATE users SET ' + ', '.join(f'{k}=%s' for k in updates) + ' WHERE id=%s', (*updates.values(), g.user['id']))
    return jsonify(message='Saved.', **updates)


# ----------------------------------------------------------------------------- back-in-stock requests
@bp.post('/api/products/<int:product_id>/notify-me')
@require_login
def ask_back_in_stock(product_id):
    with db() as con:
        if not con.execute('SELECT 1 FROM products WHERE id=%s AND deleted_at IS NULL', (product_id,)).fetchone():
            return jsonify(error='Product not found.'), 404
        con.execute('INSERT INTO stock_alerts(user_id, product_id) VALUES(%s,%s) ON CONFLICT DO NOTHING', (g.user['id'], product_id))
    return jsonify(message='We will tell you when it is back in stock.', watching=True)


@bp.delete('/api/products/<int:product_id>/notify-me')
@require_login
def cancel_back_in_stock(product_id):
    with db() as con:
        con.execute('DELETE FROM stock_alerts WHERE user_id=%s AND product_id=%s', (g.user['id'], product_id))
    return jsonify(message='Alert removed.', watching=False)


# ----------------------------------------------------------------------------- reporting a product
REPORT_REASONS = {'fake': 'Looks fake or a scam', 'illegal': 'Prohibited item', 'misleading': 'Misleading price or photos', 'other': 'Something else'}


@bp.post('/api/products/<int:product_id>/report')
@require_login
def report_product(product_id):
    if too_many_requests('product-report', 10, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    data = json_body()
    reason = str(data.get('reason', ''))
    details = str(data.get('details', '')).strip()[:500]
    if reason not in REPORT_REASONS:
        return jsonify(error='Choose a reason.'), 400
    with db() as con:
        product = con.execute('SELECT id, name, trader_id FROM products WHERE id=%s AND deleted_at IS NULL', (product_id,)).fetchone()
        if not product:
            return jsonify(error='Product not found.'), 404
        if product['trader_id'] == g.user['id']:
            return jsonify(error='This is your own product.'), 400
        added = con.execute('INSERT INTO product_reports(product_id, reporter_id, reason, details) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id',
                            (product_id, g.user['id'], reason, details)).fetchone()
        if added:
            escrow_service.notify_admins(con, 'Product reported', f"{product['name']}: {REPORT_REASONS[reason]}", 'admin')
    return jsonify(message='Thank you. Our team will review this product.')
