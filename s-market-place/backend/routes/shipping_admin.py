"""Delivery settings: the administrator's rate table, and each trader's choice between flat and dynamic delivery."""
from flask import Blueprint, g, jsonify

from auth import require_perm, require_role
import platform_settings
from database import db
from helpers import json_body
from shipping import pricing
from shipping.audit import audit
from shipping.money import kobo_to_naira
from shipping.rates import RatesError, validate_rate_payload

bp = Blueprint('shipping_admin', __name__)


def _public_rates(row):
    """Rates as the admin screen reads and writes them (naira, not kobo)."""
    naira = lambda k: float(kobo_to_naira(k))
    return {'id': row['id'], 'created_at': row['created_at'].isoformat(), 'min_fee': naira(row['min_fee_kobo']),
            'volumetric_divisor': row['volumetric_divisor'], 'max_distance_km': row['max_distance_km'], 'max_weight_kg': float(row['max_weight_kg']),
            'round_up_to': naira(row['round_up_to_kobo']), 'quote_ttl_minutes': row['quote_ttl_minutes'],
            'distance_bands': [{'upto_km': b['upto_km'], 'per_km': naira(b['per_km_kobo'])} for b in row['distance_bands']],
            'weight_bands': [{'upto_kg': b['upto_kg'], 'surcharge': naira(b['surcharge_kobo'])} for b in row['weight_bands']],
            'extra_charges': [({'name': e['name'], 'type': 'percent', 'percent_bp': e['percent_bp']} if e['type'] == 'percent'
                               else {'name': e['name'], 'type': 'fixed', 'amount': naira(e['amount_kobo'])}) for e in row['extra_charges']]}


@bp.get('/api/admin/delivery/rates')
@require_perm('delivery.manage')
def get_rates():
    with db() as con:
        row = con.execute('SELECT * FROM delivery_rate_config WHERE is_active LIMIT 1').fetchone()
        history = con.execute('SELECT id, created_at, created_by FROM delivery_rate_config ORDER BY id DESC LIMIT 20').fetchall()
    return jsonify(rates=_public_rates(row) if row else None, engine=pricing.active_engine_name(),
                   history=[{'id': h['id'], 'created_at': h['created_at'].isoformat(), 'created_by': h['created_by']} for h in history])


@bp.put('/api/admin/delivery/rates')
@require_perm('delivery.manage')
def save_rates():
    """Saving never edits an old row: it adds a new version and makes it the active one, so past orders keep their numbers."""
    try:
        clean = validate_rate_payload(json_body())
    except RatesError as error:
        return jsonify(error=str(error)), 400
    import json as _json
    with db() as con:
        old = con.execute('SELECT id FROM delivery_rate_config WHERE is_active LIMIT 1').fetchone()
        con.execute('UPDATE delivery_rate_config SET is_active=FALSE WHERE is_active')
        row = con.execute(
            """INSERT INTO delivery_rate_config(created_by, is_active, min_fee_kobo, volumetric_divisor, distance_bands, weight_bands, extra_charges,
                                                max_distance_km, max_weight_kg, round_up_to_kobo, quote_ttl_minutes)
               VALUES(%s,TRUE,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s,%s,%s) RETURNING id""",
            (g.user['id'], clean['min_fee_kobo'], clean['volumetric_divisor'], _json.dumps(clean['distance_bands']), _json.dumps(clean['weight_bands']),
             _json.dumps(clean['extra_charges']), clean['max_distance_km'], clean['max_weight_kg'], clean['round_up_to_kobo'], clean['quote_ttl_minutes'])).fetchone()
        audit(con, g.user['id'], 'delivery_rates_saved', f"rates:{row['id']}", {'previous': old['id'] if old else None, 'new': clean})
    return jsonify(message='Delivery prices saved.', id=row['id'])


@bp.get('/api/admin/delivery/platform')
@require_perm('delivery.manage')
def get_platform_delivery():
    with db() as con:
        return jsonify(enabled=platform_settings.platform_delivery_on(con), engine=pricing.active_engine_name())


@bp.put('/api/admin/delivery/platform')
@require_perm('delivery.manage')
def set_platform_delivery():
    """ON: Stech Mart collects, ships and delivers, and dynamic-delivery sellers are priced by distance and weight.
    OFF: every seller delivers on their own and is paid the delivery fee they set. Orders already placed keep the way they were priced."""
    enabled = json_body().get('enabled')
    if not isinstance(enabled, bool):
        return jsonify(error='Send enabled as true or false.'), 400
    with db() as con:
        platform_settings.put(con, platform_settings.PLATFORM_DELIVERY, 'on' if enabled else 'off', g.user['id'])
        audit(con, g.user['id'], 'platform_delivery_switched', 'platform', {'enabled': enabled})
    return jsonify(enabled=enabled, message='Stech Mart delivery is ON. Dynamic-delivery sellers are now priced by distance and weight.' if enabled
                   else 'Stech Mart delivery is OFF. Sellers deliver themselves and receive their own delivery fees.')


@bp.get('/api/trader/delivery-mode')
@require_role('trader')
def get_mode():
    with db() as con:
        user = con.execute('SELECT delivery_mode FROM users WHERE id=%s', (g.user['id'],)).fetchone()
        pickup = con.execute('SELECT 1 FROM trader_pickup_addresses WHERE trader_id=%s', (g.user['id'],)).fetchone()
        missing = con.execute("""SELECT COUNT(*) AS n FROM products WHERE trader_id=%s AND deleted_at IS NULL AND ship_weight_kg IS NULL""", (g.user['id'],)).fetchone()['n']
        on = platform_settings.platform_delivery_on(con)
    return jsonify(mode=user['delivery_mode'], has_pickup_address=bool(pickup), products_missing_weight=missing, platform_delivery_on=on)


@bp.put('/api/trader/delivery-mode')
@require_role('trader')
def set_mode():
    mode = str(json_body().get('mode', ''))
    if mode not in ('flat', 'dynamic'):
        return jsonify(error='Choose flat or dynamic delivery.'), 400
    with db() as con:
        if mode == 'dynamic' and (con.execute('SELECT country FROM users WHERE id=%s', (g.user['id'],)).fetchone()['country'] or 'ng') != 'ng':
            return jsonify(error='Distance-based delivery is only available for shops in Nigeria. Your country uses delivery price cards or your own flat fee.'), 400
        if mode == 'dynamic':
            if not con.execute('SELECT 1 FROM trader_pickup_addresses WHERE trader_id=%s', (g.user['id'],)).fetchone():
                return jsonify(error='Add your collection address first so we can work out delivery distance.'), 400
        missing = con.execute("""SELECT COUNT(*) AS n FROM products WHERE trader_id=%s AND deleted_at IS NULL AND ship_weight_kg IS NULL""", (g.user['id'],)).fetchone()['n']
        con.execute('UPDATE users SET delivery_mode=%s WHERE id=%s', (mode, g.user['id']))
        audit(con, g.user['id'], 'delivery_mode_changed', f"trader:{g.user['id']}", {'mode': mode, 'products_missing_weight': missing})
    note = f' {missing} product(s) still have no shipping weight; they cannot be bought until you add it.' if mode == 'dynamic' and missing else ''
    return jsonify(message=('Dynamic delivery is on.' if mode == 'dynamic' else 'Flat delivery fees are back on.') + note, mode=mode, products_missing_weight=missing)
