"""Fast Finger: short, time-limited price-slash deals.

Traders post a deal (a product with a percentage knocked off and a countdown). When the
countdown ends the deal shows as "Ended"; the trader can also mark it "Sold". Either way it
stays visible for 24 hours, then the system deletes it (the trader can delete it sooner).
"""

from flask import Blueprint, g, jsonify, request
from psycopg.types.json import Jsonb

import image_service
import maintenance
from auth import current_user, require_role
from categories import resolve_category
from database import db
from helpers import (TOO_MANY_MESSAGE, discount_percent, iso, json_body, too_many_requests)
import subscription_service
from routes.seller import parse_money

bp = Blueprint('deals', __name__)

MIN_MINUTES, MAX_MINUTES = 5, 1440         # a deal runs between 5 minutes and 24 hours
MAX_LIVE_DEALS_PER_TRADER = 10
MAX_EXTRA_IMAGES = 4                       # besides the main picture, same as products

# Every deal query starts from this. The inner SELECT works out two things on the database
# clock (so a wrong phone clock can't cheat the countdown):
#   status        'sold' | 'ended' | 'live'
#   seconds_left  time remaining (0 once finished)
# and keeps only deals that finished less than 24 hours ago.
DEAL_SELECT = """
    SELECT * FROM (
        SELECT d.*, u.store_name, u.username AS trader_username, u.is_verified AS trader_verified,
               CASE WHEN d.sold_at IS NOT NULL OR d.quantity <= 0 THEN 'sold'
                    WHEN d.ends_at <= NOW() THEN 'ended'
                    ELSE 'live' END AS status,
               GREATEST(0, EXTRACT(EPOCH FROM (d.ends_at - NOW())))::int AS seconds_left
        FROM flash_deals d JOIN users u ON u.id = d.trader_id
        WHERE LEAST(d.sold_at, d.ends_at) >= NOW() - INTERVAL '24 hours'
    ) deal
"""
# Live deals first (ending soonest at the top), then finished ones (most recent first).
DEAL_ORDER = ("ORDER BY (status = 'live') DESC, CASE WHEN status = 'live' THEN ends_at END ASC NULLS LAST, "
              "COALESCE(sold_at, ends_at) DESC")


def deal_dict(row):
    """A deal row shaped for the frontend."""
    deal = dict(row)
    deal['discount_percent'] = discount_percent(deal['original_price'], deal['price'])
    deal['price'] = float(deal['price'])
    deal['original_price'] = float(deal['original_price'])
    deal.pop('sold_by_trader', None)                      # internal bookkeeping
    for key in ('ends_at', 'sold_at', 'created_at'):
        deal[key] = iso(deal.get(key))
    return deal


# ----------------------------------------------------------------------------- everyone can see deals
@bp.get('/api/deals')
def list_deals():
    """All current deals: live ones with their countdown, and recently ended or sold ones."""
    maintenance.run_periodically()
    sql, params = DEAL_SELECT, []
    if request.args.get('mine') == '1':                    # a trader looking at only their own deals
        user = current_user()
        if not user:
            return jsonify(deals=[])
        sql += ' WHERE trader_id = %s'
        params.append(user['id'])
    elif request.args.get('q') or request.args.get('category'):   # shoppers searching or browsing by category
        clauses = []
        for word in request.args.get('q', '').split()[:6]:                 # every word must match the title, description, category or shop
            like = '%' + word.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
            clauses.append('(title ILIKE %s OR description ILIKE %s OR category ILIKE %s OR store_name ILIKE %s OR trader_username ILIKE %s)')
            params += [like] * 5
        if request.args.get('category'):
            clauses.append('LOWER(category) = LOWER(%s)')
            params.append(request.args['category'][:40])
        sql += ' WHERE ' + ' AND '.join(clauses) if clauses else ''
    elif 'ids' in request.args:                              # the cart asks only for the deals it holds
        ids = [int(x) for x in request.args['ids'].split(',') if x.strip().isdigit()][:50]
        if not ids:
            return jsonify(deals=[])
        sql += ' WHERE id = ANY(%s)'
        params.append(ids)
    with db() as con:
        rows = con.execute(f'{sql} {DEAL_ORDER} LIMIT 100', params).fetchall()
    return jsonify(deals=[deal_dict(row) for row in rows])


@bp.get('/api/deals/categories')
def deal_categories():
    """Categories that have at least one listed deal, with counts (for the filter chips on the Fast Finger screen)."""
    with db() as con:
        rows = con.execute(f'SELECT category, COUNT(*)::int AS n FROM ({DEAL_SELECT}) listed GROUP BY category ORDER BY n DESC, category').fetchall()
    return jsonify(categories=[{'name': r['category'], 'count': r['n']} for r in rows])


@bp.get('/api/deals/<int:deal_id>')
def deal_detail(deal_id):
    """One deal in full (the preview page), plus a few other deals from the same shop or category."""
    maintenance.run_periodically()
    with db() as con:
        row = con.execute(f'{DEAL_SELECT} WHERE id = %s', (deal_id,)).fetchone()
        if not row:
            return jsonify(error='This deal has been removed. Finished deals disappear 24 hours after they end.'), 404
        more = con.execute(f"{DEAL_SELECT} WHERE id <> %s AND status = 'live' AND (trader_id = %s OR LOWER(category) = LOWER(%s)) "
                           "ORDER BY (trader_id = %s) DESC, ends_at ASC LIMIT 12", (deal_id, row['trader_id'], row['category'], row['trader_id'])).fetchall()
    return jsonify(deal=deal_dict(row), related=[deal_dict(r) for r in more])


# ----------------------------------------------------------------------------- traders post and manage deals
EDITABLE = ('title', 'description', 'image', 'extra_images', 'category', 'original_price', 'price', 'quantity')
DURATION_MESSAGE = 'Choose how long the deal should run (5 minutes to 24 hours).'


def clean_deal_fields(data):
    """Check a complete set of deal details. Returns (clean_fields, error_message)."""
    title, description = str(data.get('title', '')).strip(), str(data.get('description') or '').strip()
    image = str(data.get('image') or '').strip()
    original, price = parse_money(data.get('original_price')), parse_money(data.get('price'))
    try:
        quantity = int(data.get('quantity'))                # how many can be bought at the deal price
    except (TypeError, ValueError):
        quantity = -1

    if not 1 <= len(title) <= 120:
        return None, 'Enter a deal title of up to 120 characters.'
    if len(description) > 1000:
        return None, 'Keep the description under 1000 characters.'
    if image and (not image.startswith('https://') or len(image) > 500):
        return None, 'The image must be an https:// link or an uploaded file.'
    extras = data.get('extra_images') or []
    if not isinstance(extras, list) or not all(isinstance(u, str) for u in extras):
        return None, 'The extra pictures were not understood.'
    extras = [u.strip() for u in extras if u.strip()]
    if len(extras) > MAX_EXTRA_IMAGES:
        return None, f'You can add up to {MAX_EXTRA_IMAGES} extra pictures.'
    if not all(u.startswith('https://') and len(u) <= 500 for u in extras):
        return None, 'Each picture must be an https:// link or an uploaded file.'
    if original is None or price is None or original <= 0:
        return None, 'Enter a valid original price and discount.'
    if price >= original:
        return None, 'The deal price must be lower than the original price.'
    if not 1 <= quantity <= 1000:
        return None, 'Enter how many are available at this price (1 to 1000).'
    return {'title': title, 'description': description, 'image': image, 'extra_images': extras, 'original_price': original,
            'price': price, 'quantity': quantity}, None


def _minutes(data):
    """The chosen running time in minutes, or None when it is missing or out of range."""
    try:
        minutes = int(data.get('duration_minutes'))
    except (TypeError, ValueError):
        return None
    return minutes if MIN_MINUTES <= minutes <= MAX_MINUTES else None


def _change_deal(deal_id, data, reactivate):
    """Edit one of my deals; with `reactivate` also start its countdown again."""
    changes = {key: data[key] for key in EDITABLE if key in data}
    minutes = _minutes(data) if reactivate else None
    if reactivate and minutes is None:
        return jsonify(error=DURATION_MESSAGE), 400
    if not changes and not reactivate:
        return jsonify(error='No deal changes were provided.'), 400

    with db() as con:
        current = con.execute('SELECT *, (sold_at IS NULL AND ends_at > NOW() AND quantity > 0) AS live FROM flash_deals '
                              'WHERE id=%s AND trader_id=%s FOR UPDATE', (deal_id, g.user['id'])).fetchone()
        if not current:
            return jsonify(error='Deal not found. Finished deals are removed after 24 hours.'), 404
        if reactivate:
            if current['live']:
                return jsonify(error='This deal is still live.'), 409
            if not subscription_service.subscription_allows_pro_features(con, g.user['id']):
                return jsonify(error='Your trial or subscription has ended. Renew to post Fast Finger deals.',
                               subscription_required=True, feature='fast_finger'), 403
            live = con.execute('SELECT COUNT(*) AS n FROM flash_deals WHERE trader_id=%s AND sold_at IS NULL AND ends_at > NOW()',
                               (g.user['id'],)).fetchone()['n']
            if live >= MAX_LIVE_DEALS_PER_TRADER:
                return jsonify(error=f'You can have up to {MAX_LIVE_DEALS_PER_TRADER} live deals at a time. Delete or wait for one to end.'), 400

        # Check what will actually be saved. A sold-out quantity (0) is fine when only editing other details.
        merged = {key: changes.get(key, current[key]) for key in EDITABLE if key != 'category'}
        if not reactivate and 'quantity' not in changes and current['quantity'] == 0:
            merged['quantity'] = 1
        fields, error = clean_deal_fields(merged)
        if error:
            return jsonify(error=error), 400
        saved = {key: fields[key] for key in changes if key != 'category'}      # only what was sent, so reserved quantities aren't overwritten
        if 'category' in changes:
            saved['category'], error = resolve_category(con, changes['category'], g.user['id'])
            if error:
                return jsonify(error=error), 400
        if 'extra_images' in saved:
            saved['extra_images'] = Jsonb(saved['extra_images'])
        if reactivate:
            saved['quantity'] = fields['quantity']

        sets, params = [f'{key}=%s' for key in saved], list(saved.values())
        if reactivate:
            sets += ["ends_at = NOW() + %s::int * INTERVAL '1 minute'", 'sold_at = NULL', 'sold_by_trader = FALSE']
            params.append(minutes)
        con.execute(f'UPDATE flash_deals SET {", ".join(sets)} WHERE id=%s', (*params, deal_id))
        if current['image'] and 'image' in saved and saved['image'] != current['image']:
            image_service.queue_image_deletion(con, current['image'])
        if 'extra_images' in changes:
            for url in set(current['extra_images'] or []) - set(fields['extra_images']):
                image_service.queue_image_deletion(con, url)
        deal = con.execute(f'{DEAL_SELECT} WHERE id = %s', (deal_id,)).fetchone()
    return jsonify(message='Your deal is live again!' if reactivate else 'Deal updated.',
                   deal=deal_dict(deal) if deal else None)


@bp.patch('/api/trader/deals/<int:deal_id>')
@require_role('trader')
def edit_deal(deal_id):
    """Change the details of one of my deals."""
    if too_many_requests('deal-edit', 60, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    return _change_deal(deal_id, json_body(), reactivate=False)


@bp.post('/api/trader/deals/<int:deal_id>/reactivate')
@require_role('trader')
def reactivate_deal(deal_id):
    """Run an ended or sold deal again, optionally with changed details."""
    if too_many_requests('deal', 30, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    return _change_deal(deal_id, json_body(), reactivate=True)

@bp.post('/api/trader/deals')
@require_role('trader')
def post_deal():
    """Post a new deal: title, the original price, the slashed price and how long it runs."""
    if too_many_requests('deal', 30, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    data = json_body()
    fields, error = clean_deal_fields({'quantity': 1, **data})
    minutes = _minutes(data)
    if not error and minutes is None:
        error = DURATION_MESSAGE
    if error:
        return jsonify(error=error), 400
    title, description, image, extras = fields['title'], fields['description'], fields['image'], fields['extra_images']
    original, price, quantity = fields['original_price'], fields['price'], fields['quantity']

    with db() as con:
        if not subscription_service.subscription_allows_pro_features(con, g.user['id']):
            return jsonify(
                error='Your trial or subscription has ended. Renew to post Fast Finger deals.',
                subscription_required=True,
                feature='fast_finger'
            ), 403

        live = con.execute("SELECT COUNT(*) AS n FROM flash_deals WHERE trader_id=%s AND sold_at IS NULL AND ends_at > NOW()",
                           (g.user['id'],)).fetchone()['n']
        if live >= MAX_LIVE_DEALS_PER_TRADER:
            return jsonify(error=f'You can have up to {MAX_LIVE_DEALS_PER_TRADER} live deals at a time. Delete or wait for one to end.'), 400
        category, error = resolve_category(con, data.get('category') or 'General', g.user['id'])
        if error:
            return jsonify(error=error), 400
        row = con.execute(
            "INSERT INTO flash_deals(trader_id,title,description,image,extra_images,category,original_price,price,quantity,ends_at) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s, NOW() + %s::int * INTERVAL '1 minute') RETURNING id",
            (g.user['id'], title, description, image, Jsonb(extras), category, original, price, quantity, minutes)).fetchone()
        deal = con.execute(f'{DEAL_SELECT} WHERE id = %s', (row['id'],)).fetchone()
    return jsonify(message='Your deal is live!', deal=deal_dict(deal))


@bp.post('/api/trader/deals/<int:deal_id>/sold')
@require_role('trader')
def mark_deal_sold(deal_id):
    """Mark a deal as sold (it stops counting down and shows "Sold")."""
    with db() as con:
        done = con.execute('UPDATE flash_deals SET sold_at = NOW(), sold_by_trader = TRUE WHERE id=%s AND trader_id=%s AND sold_at IS NULL RETURNING id',
                           (deal_id, g.user['id'])).fetchone()
    if not done:
        return jsonify(error='Deal not found, or it is already marked as sold.'), 404
    return jsonify(message='Marked as sold. It will be removed automatically after 24 hours.')


@bp.delete('/api/trader/deals/<int:deal_id>')
@require_role('trader')
def delete_deal(deal_id):
    """Delete one of your deals right away."""
    with db() as con:
        done = con.execute('DELETE FROM flash_deals WHERE id=%s AND trader_id=%s RETURNING id, image, extra_images', (deal_id, g.user['id'])).fetchone()
        if done:
            for url in [done['image'], *(done['extra_images'] or [])]:
                image_service.queue_image_deletion(con, url)   # remove the pictures from Cloudinary too
    if not done:
        return jsonify(error='Deal not found.'), 404
    return jsonify(message='Deal deleted.')
