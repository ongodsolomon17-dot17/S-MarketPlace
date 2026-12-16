"""Shipments and delivery sponsorship: what traders see (their own only) and what admins manage."""
from datetime import datetime, timezone

from flask import Blueprint, g, jsonify, request

from auth import require_perm, require_role
from database import db
from helpers import int_arg, iso, json_body
from shipping import sponsorship
from shipping.audit import audit
from shipping.money import kobo_to_naira, naira_to_kobo

bp = Blueprint('shipments', __name__)
STATUSES = ('pending', 'awaiting_pickup', 'picked_up', 'in_transit', 'delivered', 'failed', 'cancelled')
naira = lambda k: None if k is None else float(kobo_to_naira(k))


def _view(row, admin=False):
    """One shipment as JSON. Actual courier cost and margin are for admins only."""
    out = {'id': row['id'], 'order_id': row['order_id'], 'status': row['status'], 'pricing_mode': row['pricing_mode'], 'engine': row['engine'],
           'pickup': row['pickup'], 'dropoff': row['dropoff'], 'items': row['items'], 'packages': row['packages'],
           'actual_kg': row['actual_g'] / 1000, 'volumetric_kg': row['volumetric_g'] / 1000, 'chargeable_kg': row['chargeable_g'] / 1000,
           'distance_km': round(row['distance_m'] / 1000, 1), 'distance_method': row['distance_method'],
           'delivery_fee': naira(row['full_fee_kobo']), 'sponsored_by_you': naira(row['sponsor_trader_kobo']),
           'sponsored_by_platform': naira(row['sponsor_platform_kobo']), 'buyer_paid': naira(row['buyer_fee_kobo']),
           'breakdown': [{'label': b['label'], 'amount': naira(b['kobo'])} for b in row['breakdown']], 'plan_seq': row['plan_seq'],
           'courier_name': row['courier_name'], 'tracking_ref': row['tracking_ref'], 'created_at': iso(row['created_at']),
           'picked_up_at': iso(row['picked_up_at']), 'delivered_at': iso(row['delivered_at'])}
    if admin:
        out.update(trader_id=row['trader_id'], buyer_id=row['buyer_id'], trader_name=row.get('trader_name'), buyer_name=row.get('buyer_name'), promo_id=row['promo_id'], actual_cost=naira(row['actual_cost_kobo']),
                   margin=None if row['actual_cost_kobo'] is None else naira(row['buyer_fee_kobo'] + row['sponsor_trader_kobo'] - row['actual_cost_kobo']))
        # margin = what the platform collects for this delivery (the buyer's share + the part the trader sponsors) minus what the courier cost.
        # A platform promo is a discount the platform absorbs: it is never income, it simply lowers what the buyer pays.
    else:
        out['dropoff'] = {k: v for k, v in row['dropoff'].items() if k not in ('latitude', 'longitude')}
    return out


# ----------------------------------------------------------------------------- trader
@bp.get('/api/trader/shipments')
@require_role('trader')
def my_shipments():
    page = int_arg('page', 1, 1, 10000)
    with db() as con:
        rows = con.execute('SELECT * FROM shipments WHERE trader_id=%s ORDER BY id DESC LIMIT 31 OFFSET %s', (g.user['id'], (page - 1) * 30)).fetchall()
    return jsonify(shipments=[_view(r) for r in rows[:30]], has_more=len(rows) > 30)


@bp.get('/api/trader/shipments/<int:shipment_id>')
@require_role('trader')
def my_shipment(shipment_id):
    with db() as con:
        row = con.execute('SELECT * FROM shipments WHERE id=%s AND trader_id=%s', (shipment_id, g.user['id'])).fetchone()
    return (jsonify(shipment=_view(row)) if row else (jsonify(error='Shipment not found.'), 404))


@bp.get('/api/trader/delivery-sponsorship')
@require_role('trader')
def get_sponsorship():
    with db() as con:
        rule = sponsorship.trader_rule(con, g.user['id'])
    if not rule:
        return jsonify(rule={'mode': 'none', 'fixed': 0, 'percent': 0, 'cap': None})
    return jsonify(rule={'mode': rule['mode'], 'fixed': naira(rule['fixed_kobo']), 'percent': rule['percent_bp'] / 100, 'cap': naira(rule['cap_kobo'])})


@bp.put('/api/trader/delivery-sponsorship')
@require_role('trader')
def set_sponsorship():
    clean, error = sponsorship.validate_rule(json_body())
    if error:
        return jsonify(error=error), 400
    with db() as con:
        con.execute("""INSERT INTO delivery_sponsorships(trader_id, mode, fixed_kobo, percent_bp, cap_kobo, updated_at) VALUES(%s,%s,%s,%s,%s,NOW())
                       ON CONFLICT (trader_id) DO UPDATE SET mode=EXCLUDED.mode, fixed_kobo=EXCLUDED.fixed_kobo, percent_bp=EXCLUDED.percent_bp,
                       cap_kobo=EXCLUDED.cap_kobo, updated_at=NOW()""", (g.user['id'], clean['mode'], clean['fixed_kobo'], clean['percent_bp'], clean['cap_kobo']))
        audit(con, g.user['id'], 'delivery_sponsorship_set', f"trader:{g.user['id']}", clean)
    return jsonify(message='Delivery sponsorship saved. It applies to new orders only.')


# ----------------------------------------------------------------------------- admin
def _promo_view(p):
    return {'id': p['id'], 'name': p['name'], 'kind': p['kind'], 'fixed': naira(p['fixed_kobo']), 'percent': p['percent_bp'] / 100, 'cap': naira(p['cap_kobo']),
            'min_items': naira(p['min_items_kobo']), 'trader_id': p['trader_id'], 'starts_at': iso(p['starts_at']), 'ends_at': iso(p['ends_at']),
            'budget': naira(p['budget_kobo']), 'spent': naira(p['spent_kobo']), 'is_active': p['is_active'], 'trader_name': p.get('trader_name')}


@bp.get('/api/admin/delivery/promos')
@require_perm('delivery.manage')
def list_promos():
    with db() as con:
        rows = con.execute("""SELECT d.*, COALESCE(NULLIF(u.store_name, ''), u.username) AS trader_name
                                FROM delivery_promos d LEFT JOIN users u ON u.id = d.trader_id ORDER BY d.id DESC LIMIT 100""").fetchall()
    return jsonify(promos=[_promo_view(p) for p in rows])


@bp.post('/api/admin/delivery/promos')
@require_perm('delivery.manage')
def create_promo():
    data = json_body()
    name = str(data.get('name', '')).strip()
    clean, error = sponsorship.validate_rule({**data, 'mode': data.get('kind')})
    if error or clean['mode'] == 'none' or not 2 <= len(name) <= 80:
        return jsonify(error=error or 'Give the campaign a name (2 to 80 characters) and choose fixed, percent or full.'), 400
    try:
        ends = datetime.fromisoformat(str(data.get('ends_at')).replace('Z', '+00:00'))
        if ends.tzinfo is None:
            ends = ends.replace(tzinfo=timezone.utc)
        starts = datetime.fromisoformat(str(data['starts_at']).replace('Z', '+00:00')) if data.get('starts_at') else datetime.now(timezone.utc)
        if starts.tzinfo is None:
            starts = starts.replace(tzinfo=timezone.utc)
        if ends <= starts or ends <= datetime.now(timezone.utc):
            return jsonify(error='The end date must be in the future and after the start.'), 400
        budget = naira_to_kobo(data['budget']) if data.get('budget') not in (None, '') else None
        min_items = naira_to_kobo(data.get('min_items') or 0)
        if (budget is not None and not 0 < budget <= 10**12) or not 0 <= min_items <= 10**12:
            return jsonify(error='Budget and minimum order must be sensible amounts.'), 400
        trader_id = int(data['trader_id']) if data.get('trader_id') not in (None, '') else None
    except (TypeError, ValueError, KeyError, ArithmeticError):
        return jsonify(error='Enter valid dates, budget and trader.'), 400
    with db() as con:
        if trader_id is not None and not con.execute("SELECT 1 FROM users WHERE id=%s AND role='trader'", (trader_id,)).fetchone():
            return jsonify(error='That trader does not exist.'), 400
        row = con.execute("""INSERT INTO delivery_promos(name, kind, fixed_kobo, percent_bp, cap_kobo, min_items_kobo, trader_id, starts_at, ends_at, budget_kobo, created_by)
                             VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                          (name, clean['mode'], clean['fixed_kobo'], clean['percent_bp'], clean['cap_kobo'], min_items, trader_id, starts, ends, budget, g.user['id'])).fetchone()
        audit(con, g.user['id'], 'delivery_promo_created', f"promo:{row['id']}", {'name': name, **clean, 'trader_id': trader_id, 'budget_kobo': budget})
    return jsonify(message='Promo campaign created.', id=row['id'])


@bp.patch('/api/admin/delivery/promos/<int:promo_id>')
@require_perm('delivery.manage')
def toggle_promo(promo_id):
    active = bool(json_body().get('is_active'))
    with db() as con:
        row = con.execute('UPDATE delivery_promos SET is_active=%s WHERE id=%s RETURNING id', (active, promo_id)).fetchone()
        if not row:
            return jsonify(error='Campaign not found.'), 404
        audit(con, g.user['id'], 'delivery_promo_toggled', f'promo:{promo_id}', {'is_active': active})
    return jsonify(message='Campaign switched on.' if active else 'Campaign switched off.')


ADMIN_SHIPMENTS = ("""SELECT s.*, COALESCE(NULLIF(t.store_name, ''), t.username) AS trader_name, b.username AS buyer_name
                      FROM shipments s JOIN users t ON t.id = s.trader_id JOIN users b ON b.id = s.buyer_id""")


@bp.get('/api/admin/shipments/summary')
@require_perm('delivery.manage')
def shipments_summary():
    """Money picture for deliveries where the courier cost has been entered (margin only makes sense for those)."""
    with db() as con:
        row = con.execute("""SELECT COUNT(*)::int AS shipments,
               COUNT(*) FILTER (WHERE status NOT IN ('cancelled'))::int AS active,
               COALESCE(SUM(buyer_fee_kobo) FILTER (WHERE status <> 'cancelled'), 0)::bigint AS buyer_paid,
               COALESCE(SUM(sponsor_trader_kobo) FILTER (WHERE status <> 'cancelled'), 0)::bigint AS trader_sponsored,
               COALESCE(SUM(sponsor_platform_kobo) FILTER (WHERE status <> 'cancelled'), 0)::bigint AS platform_sponsored,
               COUNT(*) FILTER (WHERE actual_cost_kobo IS NOT NULL AND status <> 'cancelled')::int AS with_cost,
               COALESCE(SUM(actual_cost_kobo) FILTER (WHERE status <> 'cancelled'), 0)::bigint AS actual_cost,
               COALESCE(SUM(buyer_fee_kobo + sponsor_trader_kobo - actual_cost_kobo) FILTER (WHERE actual_cost_kobo IS NOT NULL AND status <> 'cancelled'), 0)::bigint AS margin
               FROM shipments WHERE pricing_mode = 'dynamic'""").fetchone()
    return jsonify({k: (naira(v) if k in ('buyer_paid', 'trader_sponsored', 'platform_sponsored', 'actual_cost', 'margin') else v) for k, v in row.items()})


@bp.get('/api/admin/shipments')
@require_perm('delivery.manage')
def all_shipments():
    page = int_arg('page', 1, 1, 10000)
    status = request.args.get('status', '')
    with db() as con:
        if status in STATUSES:
            rows = con.execute(ADMIN_SHIPMENTS + ' WHERE s.status=%s ORDER BY s.id DESC LIMIT 51 OFFSET %s', (status, (page - 1) * 50)).fetchall()
        else:
            rows = con.execute(ADMIN_SHIPMENTS + ' ORDER BY s.id DESC LIMIT 51 OFFSET %s', ((page - 1) * 50,)).fetchall()
    return jsonify(shipments=[_view(r, admin=True) for r in rows[:50]], has_more=len(rows) > 50)


@bp.patch('/api/admin/shipments/<int:shipment_id>')
@require_perm('delivery.manage')
def update_shipment(shipment_id):
    """Fulfilment details only (status, courier, tracking, actual cost). Pricing columns are frozen by the database."""
    data = json_body()
    sets, args = [], []
    if 'status' in data:
        if data['status'] not in STATUSES:
            return jsonify(error='Unknown status.'), 400
        sets.append('status=%s'); args.append(data['status'])
        if data['status'] == 'picked_up':
            sets.append('picked_up_at=COALESCE(picked_up_at, NOW())')
        if data['status'] == 'delivered':
            sets.append('delivered_at=COALESCE(delivered_at, NOW())')
    for key, limit in (('courier_name', 80), ('tracking_ref', 80)):
        if key in data:
            value = str(data[key]).strip()
            if len(value) > limit:
                return jsonify(error=f'{key} is too long.'), 400
            sets.append(f'{key}=%s'); args.append(value)
    if 'actual_cost' in data:
        try:
            kobo = naira_to_kobo(data['actual_cost']) if data['actual_cost'] not in (None, '') else None
            if kobo is not None and not 0 <= kobo <= 10**11:
                raise ValueError
        except (TypeError, ValueError, ArithmeticError):
            return jsonify(error='Enter the actual courier cost in naira.'), 400
        sets.append('actual_cost_kobo=%s'); args.append(kobo)
    if not sets:
        return jsonify(error='Nothing to update.'), 400
    with db() as con:
        row = con.execute(f"UPDATE shipments SET {', '.join(sets)}, updated_at=NOW() WHERE id=%s RETURNING id", (*args, shipment_id)).fetchone()
        if not row:
            return jsonify(error='Shipment not found.'), 404
        audit(con, g.user['id'], 'shipment_updated', f'shipment:{shipment_id}', {k: data[k] for k in data if k in ('status', 'courier_name', 'tracking_ref', 'actual_cost')})
    return jsonify(message='Shipment updated.')
