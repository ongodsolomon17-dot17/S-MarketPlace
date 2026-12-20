"""Delivery settings: the administrator's rate table, and each trader's choice between flat and dynamic delivery."""
from flask import Blueprint, g, jsonify, request

from auth import require_perm, require_role
import countries
import escrow_service
import platform_settings
import staff_service as ss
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


def _scope_country(requested):
    """Which country this admin is working on. Staff are fixed to their own country; the super admin picks (default Nigeria)."""
    own = g.staff.get('country')
    code = (own or str(requested or 'ng')).lower()[:2]
    return code if ss.can_see_country(g.staff, code) else None


def _flag_view(con, code):
    row = con.execute('SELECT country, name, currency, currency_symbol, launched, dynamic_delivery_on, platform_delivery_allowed, platform_delivery_on FROM country_settings WHERE country=%s', (code,)).fetchone()
    has_rates = bool(con.execute('SELECT 1 FROM delivery_rate_config WHERE is_active AND country=%s', (code,)).fetchone())
    return {'country': code, 'name': row['name'], 'currency': row['currency'], 'symbol': row['currency_symbol'], 'dynamic_on': row['dynamic_delivery_on'], 'has_rates': has_rates,
            'platform_allowed': row['platform_delivery_allowed'], 'platform_on': bool(row['platform_delivery_on'] and row['platform_delivery_allowed'] and row['dynamic_delivery_on'])}


@bp.get('/api/admin/delivery/rates')
@require_perm('delivery.manage')
def get_rates():
    code = _scope_country(request.args.get('country'))
    if not code:
        return jsonify(error='You can only see your own country.'), 403
    with db() as con:
        row = con.execute('SELECT * FROM delivery_rate_config WHERE is_active AND country=%s LIMIT 1', (code,)).fetchone()
        history = con.execute('SELECT id, created_at, created_by FROM delivery_rate_config WHERE country=%s ORDER BY id DESC LIMIT 20', (code,)).fetchall()
        if not con.execute('SELECT 1 FROM country_settings WHERE country=%s', (code,)).fetchone():
            return jsonify(error='Unknown country.'), 404
        flags = _flag_view(con, code)
        choices = [] if g.staff.get('country') else [{'code': r['country'], 'name': r['name']} for r in con.execute("SELECT country, name FROM country_settings WHERE launched OR country='ng' ORDER BY name").fetchall()]
    return jsonify(rates=_public_rates(row) if row else None, engine=pricing.active_engine_name(), country=flags, countries=choices, is_super=g.staff.get('kind') == 'super',
                   history=[{'id': h['id'], 'created_at': h['created_at'].isoformat(), 'created_by': h['created_by']} for h in history])


@bp.put('/api/admin/delivery/rates')
@require_perm('delivery.manage')
def save_rates():
    """Saving never edits an old row: it adds a new version and makes it the active one, so past orders keep their numbers."""
    body = json_body()
    code = _scope_country(body.get('country') or request.args.get('country'))
    if not code:
        return jsonify(error='You can only change your own country.'), 403
    try:
        clean = validate_rate_payload(body)
    except RatesError as error:
        return jsonify(error=str(error)), 400
    import json as _json
    with db() as con:
        if not con.execute('SELECT 1 FROM country_settings WHERE country=%s', (code,)).fetchone():
            return jsonify(error='Unknown country.'), 404
        old = con.execute('SELECT id FROM delivery_rate_config WHERE is_active AND country=%s LIMIT 1', (code,)).fetchone()
        con.execute('UPDATE delivery_rate_config SET is_active=FALSE WHERE is_active AND country=%s', (code,))
        row = con.execute(
            """INSERT INTO delivery_rate_config(created_by, is_active, country, min_fee_kobo, volumetric_divisor, distance_bands, weight_bands, extra_charges,
                                                max_distance_km, max_weight_kg, round_up_to_kobo, quote_ttl_minutes)
               VALUES(%s,TRUE,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s,%s,%s) RETURNING id""",
            (g.user['id'], code, clean['min_fee_kobo'], clean['volumetric_divisor'], _json.dumps(clean['distance_bands']), _json.dumps(clean['weight_bands']),
             _json.dumps(clean['extra_charges']), clean['max_distance_km'], clean['max_weight_kg'], clean['round_up_to_kobo'], clean['quote_ttl_minutes'])).fetchone()
        audit(con, g.user['id'], 'delivery_rates_saved', f"rates:{row['id']}", {'country': code, 'previous': old['id'] if old else None, 'new': clean})
        ss.log(con, g.staff, 'delivery.rates', 'finance', target_type='country', target_label=code.upper(), impact=True, country=code, after={'rates_id': row['id']})
    return jsonify(message='Delivery prices saved.', id=row['id'])


@bp.get('/api/admin/delivery/platform')
@require_perm('delivery.manage')
def get_platform_delivery():
    code = _scope_country(request.args.get('country'))
    if not code:
        return jsonify(error='You can only see your own country.'), 403
    with db() as con:
        return jsonify(enabled=platform_settings.platform_delivery_on(con, code), engine=pricing.active_engine_name(), **_flag_view(con, code))


@bp.put('/api/admin/delivery/platform')
@require_perm('delivery.manage')
def set_delivery_switches():
    """Per-country switches. dynamic_on: the distance/weight engine becomes available to traders there (needs saved rates).
    platform_on: Stech Mart delivers and receives the fee; the super admin must first allow it for that country (platform_allowed).
    Orders already placed keep the way they were priced."""
    body = json_body()
    code = _scope_country(body.get('country') or request.args.get('country'))
    if not code:
        return jsonify(error='You can only change your own country.'), 403
    for key in ('dynamic_on', 'platform_on', 'platform_allowed', 'enabled'):
        if key in body and not isinstance(body[key], bool):
            return jsonify(error='Send each switch as true or false.'), 400
    # The older single switch ({"enabled": true}) only ever meant Nigeria: it turns Nigeria's dynamic delivery and Stech Mart delivery on or off together.
    legacy = 'enabled' in body and not any(k in body for k in ('dynamic_on', 'platform_on', 'platform_allowed'))
    if legacy:
        if code != 'ng':
            return jsonify(error='Use the dynamic delivery and Stech Mart delivery switches for this country.'), 400
        body['dynamic_on'] = body['platform_on'] = body['enabled']
    with db() as con:
        row = con.execute('SELECT * FROM country_settings WHERE country=%s FOR UPDATE', (code,)).fetchone()
        if not row:
            return jsonify(error='Unknown country.'), 404
        dyn, allowed, plat = row['dynamic_delivery_on'], row['platform_delivery_allowed'], row['platform_delivery_on']
        n_dyn, n_allowed, n_plat = body.get('dynamic_on', dyn), body.get('platform_allowed', allowed), body.get('platform_on', plat)
        if n_allowed != allowed and g.staff.get('kind') != 'super':
            return jsonify(error='Only the super admin can allow or withdraw Stech Mart delivery for a country.'), 403
        if n_dyn and not dyn and not legacy and not con.execute('SELECT 1 FROM delivery_rate_config WHERE is_active AND country=%s', (code,)).fetchone():
            return jsonify(error='Save this country\'s delivery prices first, then switch dynamic delivery on.'), 409
        if n_plat and not n_allowed:
            return jsonify(error='Stech Mart delivery is not allowed in this country yet. The super admin must give permission first.'), 403
        if n_plat and not n_dyn:
            return jsonify(error='Switch dynamic delivery on first. Stech Mart delivery uses the same prices.'), 409
        if not n_allowed:
            n_plat = False                                       # permission withdrawn: the service stops with it
        if not n_dyn and n_plat:
            return jsonify(error='Switch Stech Mart delivery off before switching dynamic delivery off.'), 409
        if (n_dyn, n_allowed, n_plat) == (dyn, allowed, plat):
            return jsonify(message='Nothing changed.', enabled=_flag_view(con, code)['platform_on'], **_flag_view(con, code))
        needed = None if legacy else ss.confirm(con, body)
        if needed:
            return needed
        con.execute('UPDATE country_settings SET dynamic_delivery_on=%s, platform_delivery_allowed=%s, platform_delivery_on=%s WHERE country=%s', (n_dyn, n_allowed, n_plat, code))
        audit(con, g.user['id'], 'delivery_switches', f'country:{code}', {'dynamic': n_dyn, 'allowed': n_allowed, 'platform': n_plat})
        if n_plat != plat:
            audit(con, g.user['id'], 'platform_delivery_switched', 'platform', {'enabled': n_plat, 'country': code})
        ss.log(con, g.staff, 'delivery.switches', 'finance', target_type='country', target_label=code.upper(), impact=True, country=code,
               before={'dynamic': dyn, 'allowed': allowed, 'platform': plat}, after={'dynamic': n_dyn, 'allowed': n_allowed, 'platform': n_plat})
        if (n_dyn, n_plat) != (dyn, plat):
            _tell_traders(con, code, n_dyn, n_plat)
        if n_plat and not plat:
            for t in con.execute("SELECT id FROM users WHERE role='trader' AND country=%s AND NOT delivery_mode_chosen AND delivery_mode='flat'", (code,)).fetchall():
                maybe_default_dynamic(con, t['id'])
        view = _flag_view(con, code)
    countries.refresh_tables()
    return jsonify(message='Saved.', enabled=view['platform_on'], **view)


def _tell_traders(con, code, dyn, plat):
    text = ('Dynamic delivery is now available in your country.' if dyn else 'Dynamic delivery was switched off in your country, so delivery fees go back to your flat fees.')
    if plat:
        text += ' Stech Mart now delivers dynamic orders and receives the delivery fee. You can still choose to deliver yourself in Settings > Delivery pricing.'
    for t in con.execute("SELECT id FROM users WHERE role='trader' AND country=%s", (code,)).fetchall():
        escrow_service.notify(con, t['id'], 'Delivery update', text, 'settings')


def maybe_default_dynamic(con, trader_id):
    """Stech Mart delivery is the default where it is on: a trader who never chose, has a collection address and a weight on every product is moved to
    it (and told). Anyone not ready stays on flat fees, so nobody's products ever become unbuyable because of a default."""
    u = con.execute('SELECT delivery_mode, delivery_mode_chosen, country, role FROM users WHERE id=%s FOR UPDATE', (trader_id,)).fetchone()
    if not u or u['role'] != 'trader' or u['delivery_mode_chosen'] or u['delivery_mode'] == 'dynamic':
        return False
    if not platform_settings.platform_delivery_on(con, u['country'] or 'ng'):
        return False
    if not con.execute('SELECT 1 FROM trader_pickup_addresses WHERE trader_id=%s', (trader_id,)).fetchone():
        return False
    if con.execute('SELECT 1 FROM products WHERE trader_id=%s AND deleted_at IS NULL AND ship_weight_kg IS NULL LIMIT 1', (trader_id,)).fetchone():
        return False
    con.execute("UPDATE users SET delivery_mode='dynamic' WHERE id=%s", (trader_id,))
    escrow_service.notify(con, trader_id, 'Stech Mart delivery is on for your shop', 'Delivery is now priced by distance and weight and Stech Mart delivers your orders. '
                          'You can switch to delivering yourself any time in Settings > Delivery pricing.', 'settings')
    return True


@bp.get('/api/trader/delivery-mode')
@require_role('trader')
def get_mode():
    with db() as con:
        user = con.execute('SELECT delivery_mode, delivery_mode_chosen, country FROM users WHERE id=%s', (g.user['id'],)).fetchone()
        pickup = con.execute('SELECT 1 FROM trader_pickup_addresses WHERE trader_id=%s', (g.user['id'],)).fetchone()
        missing = con.execute("""SELECT COUNT(*) AS n FROM products WHERE trader_id=%s AND deleted_at IS NULL AND ship_weight_kg IS NULL""", (g.user['id'],)).fetchone()['n']
        flags = platform_settings.delivery_flags(con, user['country'] or 'ng')
    return jsonify(mode=user['delivery_mode'], chosen=user['delivery_mode_chosen'], has_pickup_address=bool(pickup), products_missing_weight=missing,
                   platform_delivery_on=flags['platform'], dynamic_available=flags['dynamic'])


@bp.put('/api/trader/delivery-mode')
@require_role('trader')
def set_mode():
    mode = str(json_body().get('mode', ''))
    if mode not in ('flat', 'dynamic'):
        return jsonify(error='Choose flat or dynamic delivery.'), 400
    with db() as con:
        country = con.execute('SELECT country FROM users WHERE id=%s', (g.user['id'],)).fetchone()['country'] or 'ng'
        if mode == 'dynamic' and not platform_settings.dynamic_delivery_on(con, country):
            return jsonify(error='Dynamic delivery has not been switched on in your country yet. Your own flat fees apply for now.'), 400
        if mode == 'dynamic':
            if not con.execute('SELECT 1 FROM trader_pickup_addresses WHERE trader_id=%s', (g.user['id'],)).fetchone():
                return jsonify(error='Add your collection address first so we can work out delivery distance.'), 400
        missing = con.execute("""SELECT COUNT(*) AS n FROM products WHERE trader_id=%s AND deleted_at IS NULL AND ship_weight_kg IS NULL""", (g.user['id'],)).fetchone()['n']
        con.execute('UPDATE users SET delivery_mode=%s, delivery_mode_chosen=TRUE WHERE id=%s', (mode, g.user['id']))
        audit(con, g.user['id'], 'delivery_mode_changed', f"trader:{g.user['id']}", {'mode': mode, 'products_missing_weight': missing})
    note = f' {missing} product(s) still have no shipping weight; they cannot be bought until you add it.' if mode == 'dynamic' and missing else ''
    return jsonify(message=('Dynamic delivery is on.' if mode == 'dynamic' else 'You deliver yourself and keep your delivery fees.') + note, mode=mode, products_missing_weight=missing)
