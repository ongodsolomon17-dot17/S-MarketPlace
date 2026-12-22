"""Trader tools: manage products (with categories and stock) and fulfil paid orders."""
import math
from decimal import Decimal, InvalidOperation

from flask import Blueprint, g, jsonify, request
from psycopg.types.json import Jsonb

import chat_service
import escrow_service
import image_service
import stock_alerts
from auth import require_role
from categories import resolve_category
from database import db
from helpers import (int_arg, iso, json_body, product_dict)
from product_service import RECOVERY_DAYS
import subscription_service

bp = Blueprint('seller', __name__)


# ----------------------------------------------------------------------------- product validation
def parse_money(raw):
    """Turn typed money into a Decimal with 2 decimals, or return None if it is not a valid amount."""
    try:
        amount = Decimal(str(raw))
    except Exception:    # noqa: BLE001
        return None
    if not amount.is_finite() or not 0 <= amount <= Decimal('999999999.99'):
        return None
    return amount.quantize(Decimal('0.01'))


from hashtags import PRODUCT_TAG_LIMIT, clean_hashtags

MAX_EXTRA_IMAGES = 4                      # besides the main picture, so 5 per product


def _valid_image(url):
    return url.startswith('https://') and len(url) <= 500


def _is_dynamic_shop(trader_id):
    with db() as con:
        row = con.execute('SELECT delivery_mode FROM users WHERE id=%s', (trader_id,)).fetchone()
    return bool(row and row['delivery_mode'] == 'dynamic')


def clean_product_fields(data, partial, trader_id=None):
    """Validate the product fields shared by "add" and "edit" (the category is handled separately).

    With partial=True only the fields present in `data` are checked (for edits).
    Returns (clean_fields, error_message).
    """
    fields = {}
    if 'name' in data or not partial:
        fields['name'] = str(data.get('name', '')).strip()
        if not 1 <= len(fields['name']) <= 120:
            return None, 'Enter a product name of up to 120 characters.'
    if 'description' in data or not partial:
        fields['description'] = str(data.get('description', '')).strip()
        if len(fields['description']) > 1000:
            return None, 'The description is too long (maximum 1000 characters).'
    if 'image' in data or not partial:
        fields['image'] = str(data.get('image', '')).strip()
        if fields['image'] and (not fields['image'].startswith('https://') or len(fields['image']) > 500):
            return None, 'The image must be an https:// link or an uploaded file.'
    if 'hashtags' in data or not partial:
        fields['hashtags'], tag_error = clean_hashtags(data.get('hashtags'), PRODUCT_TAG_LIMIT)
        if tag_error:
            return None, tag_error
    if 'extra_images' in data or not partial:
        extras = data.get('extra_images') or []
        if not isinstance(extras, list) or not all(isinstance(url, str) for url in extras):
            return None, 'The extra pictures were not understood.'
        extras = [url.strip() for url in extras if url.strip()]
        if len(extras) > MAX_EXTRA_IMAGES:
            return None, f'You can add up to {MAX_EXTRA_IMAGES} extra pictures.'
        if not all(_valid_image(url) for url in extras):
            return None, 'Each picture must be an https:// link or an uploaded file.'
        fields['extra_images'] = Jsonb(extras)
    if 'price' in data or not partial:
        fields['price'] = parse_money(data.get('price'))
        if fields['price'] is None:
            return None, 'Enter a valid price.'
    if 'original_price' in data or not partial:
        # The "was" price for a price slash. Empty means "no slash" (and clears an old one when editing).
        raw = data.get('original_price')
        if raw in (None, ''):
            fields['original_price'] = None
        else:
            fields['original_price'] = parse_money(raw)
            if fields['original_price'] is None or fields['original_price'] <= 0:
                return None, 'Enter a valid original price.'
    if 'show_quantity' in data or not partial:
        fields['show_quantity'] = data.get('show_quantity', True)
        if not isinstance(fields['show_quantity'], bool):
            return None, 'Choose whether to show how many are left.'
    dynamic_shop = trader_id is not None and _is_dynamic_shop(trader_id)
    kind = data.get('delivery_kind')
    if kind not in (None, '', 'free', 'dynamic', 'flat', 'per_km'):
        return None, 'Choose free delivery, buyer pays by distance and weight, a flat fee, or a price per km.'
    if kind and dynamic_shop:
        # A shop on STECH delivery chooses, per product, how the buyer is charged:
        #   free     -> the buyer pays nothing        dynamic -> priced by distance and weight (no amount to type)
        #   flat     -> one fixed amount you set       per_km  -> your own price for each km
        fields['delivery_kind'], fields['delivery_per_km'] = kind, None
        if kind == 'free':
            fields['delivery_fee'] = Decimal('0.00')
        elif kind == 'dynamic':
            fields['delivery_fee'] = Decimal('0.01')            # 0.01 only marks "paid delivery"; it is never charged
        elif kind == 'flat':
            fields['delivery_fee'] = parse_money(data.get('delivery_fee'))
            if fields['delivery_fee'] is None or not Decimal('1') <= fields['delivery_fee'] <= Decimal('1000000'):
                return None, 'Enter the flat delivery fee (between 1 and 1,000,000), or choose another delivery option.'
        else:
            rate = parse_money(data.get('delivery_per_km'))
            if rate is None or not Decimal('1') <= rate <= Decimal('100000'):
                return None, 'Enter your price per km (between 1 and 100,000), or choose another delivery option.'
            fields['delivery_fee'], fields['delivery_per_km'] = Decimal('0.01'), rate
    elif 'delivery_fee' in data or not partial:
        # 0 (or empty) means free delivery; otherwise the trader's delivery fee for this item
        raw = data.get('delivery_fee')
        fields['delivery_kind'], fields['delivery_per_km'] = None, None
        if 'delivery_fee' not in data and not partial and dynamic_shop:
            fields['delivery_fee'] = Decimal('0.01')            # a dynamic shop's new product is paid delivery (priced by distance and weight) unless Free is chosen
        elif raw in (None, '', 0, '0'):
            fields['delivery_fee'] = Decimal('0.00')
        else:
            fields['delivery_fee'] = parse_money(raw)
            if fields['delivery_fee'] is None or fields['delivery_fee'] > Decimal('1000000'):
                return None, 'Enter a delivery fee between ₦1 and ₦1,000,000, or choose free delivery.'
    shipping_error = _clean_shipping_profile(data, fields, partial)
    if shipping_error:
        return None, shipping_error
    if 'stock' in data or not partial:
        try:
            fields['stock'] = int(data.get('stock'))
        except (TypeError, ValueError):
            return None, 'Stock must be a whole number.'
        if not 0 <= fields['stock'] <= 1_000_000:
            return None, 'Stock must be between 0 and 1,000,000.'
    return fields, None


def _number(raw, low, high, places):
    """A plain positive number inside limits, or None."""
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or not low <= value <= high:
        return None
    return value.quantize(Decimal(1).scaleb(-places))


def _clean_shipping_profile(data, fields, partial):
    """Weight (kg), optional package size (cm, all three or none) and how many units fit in one carton."""
    if 'ship_weight_kg' in data or not partial:
        raw = data.get('ship_weight_kg')
        if raw in (None, ''):
            fields['ship_weight_kg'] = None
        else:
            fields['ship_weight_kg'] = _number(raw, Decimal('0.001'), Decimal('1000'), 3)
            if fields['ship_weight_kg'] is None:
                return 'Shipping weight must be between 0.001 and 1000 kg.'
    if any(k in data for k in ('ship_length_cm', 'ship_width_cm', 'ship_height_cm')) or not partial:
        raws = [data.get(k) for k in ('ship_length_cm', 'ship_width_cm', 'ship_height_cm')]
        if all(r in (None, '') for r in raws):
            dims = [None, None, None]
        elif any(r in (None, '') for r in raws):
            return 'Give the package length, width and height together, or leave all three empty.'
        else:
            dims = [_number(r, Decimal('1'), Decimal('300'), 1) for r in raws]
            if any(d is None for d in dims):
                return 'Each package size must be between 1 and 300 cm.'
        fields['ship_length_cm'], fields['ship_width_cm'], fields['ship_height_cm'] = dims
    if 'units_per_package' in data or not partial:
        raw = data.get('units_per_package', 1)
        try:
            units = int(raw if raw not in (None, '') else 1)
        except (TypeError, ValueError):
            return 'Units per package must be a whole number.'
        if not 1 <= units <= 1000:
            return 'Units per package must be between 1 and 1000.'
        fields['units_per_package'] = units
    return None


def slash_error(price, original_price):
    """A price slash only makes sense when the original price is higher than the selling price."""
    if original_price is not None and original_price <= price:
        return 'The original price must be higher than the selling price (or remove the price slash).'
    return None


# ----------------------------------------------------------------------------- products
@bp.get('/api/trader/products')
@require_role('trader')
def my_products():
    """The trader's own products: live ones and paused ones (deleted ones are listed separately)."""
    limit = int_arg('limit', 300, 1, 300)          # one page at a time; ?before=<last id seen> gets the next page
    before = int_arg('before', 0, 0, 2**62)
    with db() as con:
        rows = con.execute('SELECT * FROM products WHERE trader_id=%s AND deleted_at IS NULL AND (%s = 0 OR id < %s) ORDER BY id DESC LIMIT %s',
                           (g.user['id'], before, before, limit)).fetchall()
    return jsonify([product_dict(row) for row in rows])


@bp.post('/api/trader/products')
@require_role('trader')
def create_product():
    """Add a product. The category is picked from the list or typed in (new ones are created automatically)."""
    if g.user.get('suspended_at'):
        return jsonify(error='New products cannot be added while your account is suspended. Open Account → Moderation to see why and to appeal.'), 403

    data = json_body()
    fields, error = clean_product_fields(data, partial=False, trader_id=g.user['id'])
    if not error:
        error = slash_error(fields['price'], fields['original_price'])
    if error:
        return jsonify(error=error), 400

    with db() as con:
        if not subscription_service.subscription_allows_pro_features(con, g.user['id']):
            return jsonify(
                error='Your trial or subscription has ended. Renew to add new products.',
                subscription_required=True,
                feature='products'
            ), 403

        category, error = resolve_category(con, data.get('category'), g.user['id'])
        if error:
            return jsonify(error=error), 400
        if fields['ship_weight_kg'] is None and con.execute('SELECT delivery_mode FROM users WHERE id=%s', (g.user['id'],)).fetchone()['delivery_mode'] == 'dynamic':
            return jsonify(error='Add the shipping weight (kg). Your shop prices delivery by distance and weight.'), 400

        twin = con.execute('SELECT id FROM products WHERE trader_id=%s AND deleted_at IS NULL AND lower(name)=lower(%s) LIMIT 1',
                           (g.user['id'], fields['name'])).fetchone()
        row = con.execute(
            'INSERT INTO products(trader_id,name,price,original_price,category,description,image,stock,show_quantity,extra_images,delivery_fee,'
            'ship_weight_kg,ship_length_cm,ship_width_cm,ship_height_cm,units_per_package,hashtags,delivery_kind,delivery_per_km) '
            'VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *',
            (
                g.user['id'],
                fields['name'],
                fields['price'],
                fields['original_price'],
                category,
                fields['description'],
                fields['image'],
                fields['stock'],
                fields['show_quantity'],
                fields['extra_images'],
                fields['delivery_fee'],
                fields['ship_weight_kg'], fields['ship_length_cm'], fields['ship_width_cm'], fields['ship_height_cm'], fields['units_per_package'],
                fields['hashtags'], fields.get('delivery_kind'), fields.get('delivery_per_km')
            )
        ).fetchone()

    row['store_name'], row['trader_username'] = g.user['store_name'], g.user['username']
    return jsonify(
        message=f"Product added to {category} with {fields['stock']} item(s) in stock."
                + (' Heads-up: you already have a product with this exact name. If it is the same item, edit that one and raise its stock instead.' if twin else ''),
        product=product_dict(row), duplicate_of=twin['id'] if twin else None
    )


@bp.patch('/api/trader/products/<int:product_id>')
@require_role('trader')
def update_product(product_id):
    """Edit one of the trader's own products (price, stock, name, description, image or category)."""
    data = json_body()
    editable = ('name', 'price', 'original_price', 'category', 'description', 'image', 'extra_images', 'stock', 'show_quantity', 'delivery_fee',
                'ship_weight_kg', 'ship_length_cm', 'ship_width_cm', 'ship_height_cm', 'units_per_package', 'hashtags', 'delivery_kind', 'delivery_per_km')
    data = {key: data[key] for key in editable if key in data}
    if not data:
        return jsonify(error='No product changes were provided.'), 400
    fields, error = clean_product_fields(data, partial=True, trader_id=g.user['id'])
    if error:
        return jsonify(error=error), 400
    with db() as con:
        current = con.execute('SELECT price, original_price, image, extra_images, stock FROM products WHERE id=%s AND trader_id=%s AND deleted_at IS NULL FOR UPDATE',
                              (product_id, g.user['id'])).fetchone()
        if not current:
            return jsonify(error='Product not found in your shop.'), 404
        if 'ship_weight_kg' in fields and fields['ship_weight_kg'] is None and con.execute('SELECT delivery_mode FROM users WHERE id=%s', (g.user['id'],)).fetchone()['delivery_mode'] == 'dynamic':
            return jsonify(error='Shipping weight cannot be removed while your shop prices delivery by distance and weight.'), 400
        # Check the price slash against what will actually be saved (new values, or the existing ones).
        new_price = fields.get('price', current['price'])
        new_original = fields['original_price'] if 'original_price' in fields else current['original_price']
        error = slash_error(new_price, new_original)
        if error:
            return jsonify(error=error), 400
        if 'category' in data:
            fields['category'], error = resolve_category(con, data['category'], g.user['id'])
            if error:
                return jsonify(error=error), 400
        row = con.execute('UPDATE products SET ' + ', '.join(f'{key}=%s' for key in fields)
                          + ' WHERE id=%s AND trader_id=%s AND deleted_at IS NULL RETURNING *',
                          (*fields.values(), product_id, g.user['id'])).fetchone()
        if row and row['admin_hidden_action']:                           # edited while an admin is waiting for changes: tell that admin
            waiting = con.execute("SELECT id, created_by FROM mod_actions WHERE id=%s AND kind='edits_required' AND status='active'", (row['admin_hidden_action'],)).fetchone()
            if waiting:
                escrow_service.notify(con, waiting['created_by'], 'A trader edited a product you asked them to change',
                                      f"{row['name']} was edited (case #{waiting['id']}). Review it and unhide it if it is fixed.", 'admin')
        if row and 'stock' in fields:
            stock_alerts.after_restock(con, row['id'], current['stock'])
        if row and 'price' in fields:
            stock_alerts.after_price_change(con, row['id'], current['price'])
        if row:                                                          # pictures this product no longer shows
            before = [current['image'], *current['extra_images']]
            after = {row['image'], *row['extra_images']}
            for url in before:
                if url and url not in after:
                    image_service.queue_image_deletion(con, url)         # (kept if anything else still uses it)
    if not row:
        return jsonify(error='Product not found in your shop.'), 404
    row['store_name'], row['trader_username'] = g.user['store_name'], g.user['username']
    return jsonify(message='Product updated.', product=product_dict(row))


@bp.post('/api/trader/products/<int:product_id>/pause')
@require_role('trader')
def pause_product(product_id):
    """Pause a product: shoppers can't see or buy it, but nothing is lost and it can be resumed any time."""
    with db() as con:
        row = con.execute('UPDATE products SET is_paused=TRUE, is_active=FALSE WHERE id=%s AND trader_id=%s '
                          'AND deleted_at IS NULL AND NOT is_paused RETURNING *', (product_id, g.user['id'])).fetchone()
    if not row:
        return jsonify(error='Product not found, or it is already paused.'), 404
    return jsonify(message='Product paused. Shoppers can no longer see it. Resume it whenever you like.', product=product_dict(row))


@bp.post('/api/trader/products/<int:product_id>/resume')
@require_role('trader')
def resume_product(product_id):
    """Resume a paused product: it is visible and buyable again."""
    with db() as con:
        row = con.execute('UPDATE products SET is_paused=FALSE, is_active=TRUE WHERE id=%s AND trader_id=%s '
                          'AND deleted_at IS NULL AND is_paused AND admin_hidden_at IS NULL RETURNING *', (product_id, g.user['id'])).fetchone()
    if not row:
        return jsonify(error='Product not found, or it is not paused.'), 404
    return jsonify(message='Product resumed. Shoppers can see it again.', product=product_dict(row))


@bp.delete('/api/trader/products/<int:product_id>')
@require_role('trader')
def delete_product(product_id):
    """Delete a product. It disappears from the shop at once, but is only erased for good (picture included)
    after 30 days, and the trader can restore it until then."""
    with db() as con:
        row = con.execute('UPDATE products SET is_active=FALSE, is_paused=FALSE, deleted_at=NOW() '
                          'WHERE id=%s AND trader_id=%s AND deleted_at IS NULL RETURNING id', (product_id, g.user['id'])).fetchone()
    if not row:
        return jsonify(error='Product not found in your shop.'), 404
    return jsonify(message=f'Product deleted. It will be erased for good in {RECOVERY_DAYS} days. You can restore it until then.')


@bp.get('/api/trader/products/deleted')
@require_role('trader')
def deleted_products():
    """Products deleted in the last 30 days, each with the time left before it is erased for good."""
    with db() as con:
        rows = con.execute(
            f"""SELECT id, name, price, stock, deleted_at,
                       GREATEST(0, EXTRACT(EPOCH FROM (deleted_at + INTERVAL '{RECOVERY_DAYS} days' - NOW())))::int AS seconds_left
                FROM products WHERE trader_id=%s AND deleted_at IS NOT NULL AND purged_at IS NULL
                ORDER BY deleted_at DESC""", (g.user['id'],)).fetchall()
    return jsonify([{**dict(row), 'price': float(row['price']), 'deleted_at': iso(row['deleted_at']),
                     'days_left': math.ceil(row['seconds_left'] / 86400)} for row in rows])


@bp.post('/api/trader/products/<int:product_id>/restore')
@require_role('trader')
def restore_product(product_id):
    """Bring a deleted product back (only possible during the 30 days)."""
    with db() as con:
        row = con.execute('UPDATE products SET is_active=TRUE, is_paused=FALSE, deleted_at=NULL WHERE id=%s AND trader_id=%s '
                          'AND deleted_at IS NOT NULL AND purged_at IS NULL AND admin_hidden_at IS NULL RETURNING *', (product_id, g.user['id'])).fetchone()
    if not row:
        return jsonify(error='This product can no longer be restored.'), 404
    return jsonify(message='Product restored. It is live again.', product=product_dict(row))


# ----------------------------------------------------------------------------- orders to fulfil
@bp.get('/api/trader/orders')
@require_role('trader')
def my_sales():
    """Paid order lines for this trader's products, with the delivery details needed to ship them."""
    # ?scope=active (not delivered yet) or done (delivered), ?before=<last item id seen>&limit=N for paging
    scope = request.args.get('scope', '')
    limit = int_arg('limit', 200, 1, 200)
    before = int_arg('before', 0, 0, 2**62)
    extra = ''
    if scope == 'active':
        extra += " AND oi.fulfilment_status <> 'Delivered'"
    elif scope == 'done':
        extra += " AND oi.fulfilment_status = 'Delivered'"
    args = [g.user['id']]
    if before:
        extra += ' AND oi.id < %s'; args.append(before)
    paged = scope == 'done'
    order_by = 'oi.id DESC' if paged else 'o.paid_at DESC, oi.id DESC'
    with db() as con:
        rows = con.execute("""SELECT oi.id AS item_id, oi.order_id, oi.product_id, oi.deal_id, oi.product_name, oi.quantity, oi.unit_price, oi.fulfilment_status,
                  oi.escrow_status, oi.seller_amount, (oi.delivery_code IS NOT NULL) AS has_code,
                  (oi.code_scanned_at IS NOT NULL) AS scanned,
                  (SELECT p.image FROM products p WHERE p.id = oi.product_id) AS product_image,
                  COALESCE((SELECT json_agg(json_build_object('text', m.body, 'created_at', m.created_at) ORDER BY m.id)
                            FROM order_item_messages m WHERE m.order_item_id = oi.id), '[]'::json) AS trader_messages,
                  o.paid_at, o.shipping_name, o.shipping_phone, o.shipping_address, o.shipping_city, o.shipping_state
               FROM order_items oi JOIN orders o ON o.id = oi.order_id
               WHERE oi.trader_id = %s AND o.status = 'Paid'""" + extra + f' ORDER BY {order_by} LIMIT {limit}',
                           args).fetchall()
    lines = [{**dict(row), 'unit_price': float(row['unit_price']), 'seller_amount': float(row['seller_amount']),
              'paid_at': iso(row['paid_at'])} for row in rows]
    total = sum(Decimal(str(line['unit_price'])) * line['quantity'] for line in lines)
    return jsonify(orders=lines, total_sales=float(total), has_more=len(lines) == limit)


@bp.patch('/api/trader/order-items/<int:item_id>')
@require_role('trader')
def update_delivery_status(item_id):
    """Mark an order line as Processing, Shipped or Delivered (only the trader who owns the product can)."""
    status = str((json_body()).get('fulfilment_status', ''))
    if status not in {'Processing', 'Shipped', 'Delivered'}:
        return jsonify(error='Choose Processing, Shipped or Delivered.'), 400
    with db() as con:
        row = con.execute("""UPDATE order_items oi SET fulfilment_status=%s,
                      delivered_at = CASE WHEN %s = 'Delivered' THEN COALESCE(oi.delivered_at, NOW()) ELSE oi.delivered_at END
               FROM orders o WHERE oi.id=%s AND o.id=oi.order_id AND oi.trader_id=%s AND o.status='Paid'
               RETURNING oi.id""", (status, status, item_id, g.user['id'])).fetchone()
        if row:
            labels = {'Processing': 'The trader has packed your order and is getting it ready to ship.', 'Shipped': 'Your order has been shipped.', 'Delivered': 'The trader marked your order as delivered.'}
            chat_service.safe_order_event(con, item_id, 'Delivery update: ' + labels[status])
    if not row:
        return jsonify(error='Order line not found.'), 404
    return jsonify(message=f'Marked as {status.lower()}.')
