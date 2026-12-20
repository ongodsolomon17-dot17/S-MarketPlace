"""Selling across borders: a trader asks to sell into another country, that country's admins decide, and the destination
country's admins set what delivery into their country costs.

Rules: one request per trader and country; the trader needs a collection address (pickup) in their own country; the destination must be
live with a currency, a working payment provider, an exchange rate from the trader's currency and a delivery price card."""
import json
import re
from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, Decimal, InvalidOperation

from flask import Blueprint, g, jsonify, request

import countries as cc
import escrow_service
import moderation
import payment_providers
import platform_settings as ps
import staff_service as ss
from auth import current_user, require_login, require_perm, require_role
from database import db
from helpers import iso, json_body, too_many_requests, TOO_MANY_MESSAGE
from shipping.location_rules import clean_location

bp = Blueprint('cross_border', __name__)
REPLY_HOURS = 72
OPEN = ('pending', 'info_needed', 'approved', 'paused')
LABEL = {'pending': 'Waiting for a decision', 'info_needed': 'More information needed', 'approved': 'Selling', 'declined': 'Declined', 'paused': 'Paused',
         'revoked': 'Revoked', 'cancelled': 'Cancelled'}


def readiness(con, origin, dest):
    """None when selling origin -> dest is technically possible, otherwise the reason (shown to the trader)."""
    o, d = cc.country_row(con, origin), cc.country_row(con, dest)
    if not o or not d or not d['launched']:
        return 'That country is not open on STECH MART yet.'
    if origin == dest:
        return 'That is your own country.'
    if not payment_providers.provider_for_country(con, dest)[0]:
        return f"Payments are not switched on in {d['name']} yet."
    if cc.fx_rate(con, o['currency'], d['currency']) is None:
        return f"{d['name']} is not ready for {o['name']} traders yet (exchange rate not set)."
    if not con.execute('SELECT 1 FROM cross_border_rates WHERE dest_country=%s AND origin_country=%s', (dest, origin)).fetchone():
        return f"{d['name']} has not set delivery prices from {o['name']} yet."
    return None


def _view(r, names):
    return {'id': r['id'], 'dest': r['dest_country'], 'dest_name': names.get(r['dest_country'], r['dest_country'].upper()), 'status': r['status'], 'label': LABEL[r['status']],
            'plan': r['plan'], 'self_delivery': r['self_delivery'], 'link': r['link'], 'info_request': r['info_request'], 'decision_reason': r['decision_reason'], 'created_at': iso(r['created_at']),
            'decided_at': iso(r['decided_at']), 'due_at': iso(r['due_at']), 'by_admin': r['decided_by'] is not None}


def _names(con):
    return {r['country']: r['name'] for r in con.execute('SELECT country, name FROM country_settings').fetchall()}


@bp.get('/api/countries')
def public_countries():
    user = current_user()
    with db() as con:
        return jsonify(countries=cc.public_list(con), yours=cc.viewer_country(user))


# ====================================================================================== trader side
@bp.get('/api/trader/cross-border')
@require_role('trader')
def my_corridors():
    with db() as con:
        names = _names(con)
        mine = con.execute('SELECT * FROM cross_border_requests WHERE trader_id=%s ORDER BY id DESC', (g.user['id'],)).fetchall()
        pickup = con.execute('SELECT 1 FROM trader_pickup_addresses WHERE trader_id=%s', (g.user['id'],)).fetchone()
        origin = con.execute('SELECT country FROM users WHERE id=%s', (g.user['id'],)).fetchone()['country']
        taken = {r['dest_country'] for r in mine if r['status'] in OPEN}
        options = []
        for row in con.execute('SELECT country, name, currency FROM country_settings WHERE launched AND country<>%s ORDER BY name', (origin,)).fetchall():
            if row['country'] in taken:
                continue
            options.append({'code': row['country'], 'name': row['name'], 'currency': row['currency'], 'blocked': readiness(con, origin, row['country'])})
    return jsonify(origin=origin, origin_name=names.get(origin, origin.upper()), has_pickup=bool(pickup), requests=[_view(r, names) for r in mine], options=options)


@bp.post('/api/trader/cross-border')
@require_role('trader')
def request_corridor():
    if too_many_requests('corridor_request', 6, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    data = json_body()
    dest = cc.valid_code(data.get('dest_country'))
    plan, link = ' '.join(str(data.get('plan', '')).split()), str(data.get('link', '')).strip()
    if not dest:
        return jsonify(error='Choose a country.'), 400
    if not 50 <= len(plan) <= 1000:
        return jsonify(error='Tell the admins your plan in 50 to 1,000 characters: what you sell, how orders reach buyers and who handles returns.'), 400
    if link and (not re.match(r'^https://[^\s]{4,480}$', link)):
        return jsonify(error='The link must start with https://'), 400
    if not data.get('confirm'):
        return jsonify(error='Please confirm you will follow that country\'s laws.'), 400
    with db() as con:
        me = con.execute('SELECT id, country, suspended_at, store_name, username FROM users WHERE id=%s', (g.user['id'],)).fetchone()
        if me['suspended_at']:
            return jsonify(error='Your shop is suspended, so you cannot open new countries now.'), 403
        if not con.execute('SELECT 1 FROM trader_pickup_addresses WHERE trader_id=%s', (me['id'],)).fetchone():
            return jsonify(error='Add your collection (pickup) address first. It is where parcels are collected for cross-border orders.'), 409
        reason = readiness(con, me['country'], dest)
        if reason:
            return jsonify(error=reason), 409
        if con.execute('SELECT 1 FROM cross_border_requests WHERE trader_id=%s AND dest_country=%s AND status = ANY(%s)', (me['id'], dest, list(OPEN))).fetchone():
            return jsonify(error='You already have a request for that country.'), 409
        row = con.execute("INSERT INTO cross_border_requests(trader_id, dest_country, plan, link, due_at) VALUES(%s,%s,%s,%s,NOW() + %s * INTERVAL '1 hour') RETURNING id",
                          (me['id'], dest, plan, link, REPLY_HOURS)).fetchone()
        shop = me['store_name'] or me['username']
        for admin_id in _dest_admins(con, dest):
            escrow_service.notify(con, admin_id, 'Cross-border request', f'{shop} asks to sell in your country. Reply within {REPLY_HOURS} hours.', 'admin')
    return jsonify(message='Request sent. The admins of that country reply within 72 hours.', id=row['id'])


def _approved(con, rid):
    row = con.execute("SELECT * FROM cross_border_requests WHERE id=%s AND trader_id=%s AND status='approved' FOR UPDATE", (rid, g.user['id'])).fetchone()
    return row


@bp.get('/api/trader/cross-border/<int:rid>/hub')
@require_role('trader')
def get_hub(rid):
    with db() as con:
        row = con.execute("SELECT * FROM cross_border_requests WHERE id=%s AND trader_id=%s", (rid, g.user['id'])).fetchone()
        if not row:
            return jsonify(error='Request not found.'), 404
        hub = con.execute('SELECT contact_name, contact_phone, address, area, city, state, notes, latitude, longitude FROM trader_hubs WHERE trader_id=%s AND country=%s', (g.user['id'], row['dest_country'])).fetchone()
        flags = ps.delivery_flags(con, row['dest_country'])
        at_hub = {r['product_id'] for r in con.execute('SELECT product_id FROM product_hub_stock WHERE country=%s', (row['dest_country'],)).fetchall()}
        products = [{'id': p['id'], 'name': p['name'], 'at_hub': p['id'] in at_hub} for p in con.execute('SELECT id, name FROM products WHERE trader_id=%s AND is_active ORDER BY name LIMIT 500', (g.user['id'],)).fetchall()]
    return jsonify(dest=row['dest_country'], approved=row['status'] == 'approved', self_delivery=row['self_delivery'], hub=dict(hub) if hub else None, products=products,
                   hub_priced_by_engine=flags['dynamic'])


@bp.put('/api/trader/cross-border/<int:rid>/hub')
@require_role('trader')
def save_hub(rid):
    """Where this trader's goods first arrive in the buyer's country. Goods flagged 'at my hub' are delivered locally from here."""
    data = json_body()
    with db() as con:
        row = _approved(con, rid)
        if not row:
            return jsonify(error='This country is not open to you yet.'), 409
        dest = row['dest_country']
        clean, error = clean_location({**data, 'country': dest}, require_coords=True)
        name, phone, notes = str(data.get('contact_name', '')).strip(), str(data.get('contact_phone', '')).strip(), str(data.get('notes', '')).strip()
        if error or not (2 <= len(name) <= 120) or not (6 <= len(phone) <= 30) or len(notes) > 300:
            return jsonify(error=error or 'Add a contact name and phone for the hub (notes up to 300 characters).'), 400
        con.execute("""INSERT INTO trader_hubs(trader_id, country, contact_name, contact_phone, address, area, city, state, notes, latitude, longitude, updated_at)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW()) ON CONFLICT (trader_id, country) DO UPDATE SET contact_name=EXCLUDED.contact_name,
                       contact_phone=EXCLUDED.contact_phone, address=EXCLUDED.address, area=EXCLUDED.area, city=EXCLUDED.city, state=EXCLUDED.state, notes=EXCLUDED.notes,
                       latitude=EXCLUDED.latitude, longitude=EXCLUDED.longitude, updated_at=NOW()""",
                    (g.user['id'], dest, name, phone, clean['address'], clean['area'], clean['city'], clean['state'], notes, clean['latitude'], clean['longitude']))
    return jsonify(message='Hub saved.')


@bp.delete('/api/trader/cross-border/<int:rid>/hub')
@require_role('trader')
def delete_hub(rid):
    with db() as con:
        row = con.execute('SELECT dest_country FROM cross_border_requests WHERE id=%s AND trader_id=%s', (rid, g.user['id'])).fetchone()
        if not row:
            return jsonify(error='Request not found.'), 404
        con.execute('DELETE FROM trader_hubs WHERE trader_id=%s AND country=%s', (g.user['id'], row['dest_country']))
        con.execute('DELETE FROM product_hub_stock WHERE country=%s AND product_id IN (SELECT id FROM products WHERE trader_id=%s)', (row['dest_country'], g.user['id']))
    return jsonify(message='Hub removed. Everything goes by cargo again.')


@bp.put('/api/trader/cross-border/<int:rid>/hub-stock')
@require_role('trader')
def save_hub_stock(rid):
    """Tick the products that are already at the hub (the rest are sent by cargo when ordered). Needs a hub address."""
    ids = json_body().get('product_ids')
    if not isinstance(ids, list) or len(ids) > 500 or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        return jsonify(error='Send a list of product ids.'), 400
    with db() as con:
        row = _approved(con, rid)
        if not row:
            return jsonify(error='This country is not open to you yet.'), 409
        dest = row['dest_country']
        if not con.execute('SELECT 1 FROM trader_hubs WHERE trader_id=%s AND country=%s', (g.user['id'], dest)).fetchone():
            return jsonify(error='Set the hub address first.'), 409
        mine = {r['id'] for r in con.execute('SELECT id FROM products WHERE trader_id=%s', (g.user['id'],)).fetchall()}
        if not set(ids) <= mine:
            return jsonify(error='One of those products is not yours.'), 403
        con.execute('DELETE FROM product_hub_stock WHERE country=%s AND product_id = ANY(%s)', (dest, list(mine)))
        for pid in set(ids):
            con.execute('INSERT INTO product_hub_stock(product_id, country) VALUES(%s,%s)', (pid, dest))
    return jsonify(message=f'{len(set(ids))} product(s) marked as at your hub.')


@bp.put('/api/trader/cross-border/<int:rid>/delivery')
@require_role('trader')
def set_corridor_delivery(rid):
    """Stech Mart delivery is the default. A trader may deliver cross-border orders themselves instead: they then charge their own flat fee and keep it."""
    value = json_body().get('self_delivery')
    if not isinstance(value, bool):
        return jsonify(error='Choose Stech Mart delivery or delivering yourself.'), 400
    with db() as con:
        row = _approved(con, rid)
        if not row:
            return jsonify(error='This country is not open to you yet.'), 409
        con.execute('UPDATE cross_border_requests SET self_delivery=%s WHERE id=%s', (value, rid))
    return jsonify(message='You deliver these orders and keep your delivery fee.' if value else 'Stech Mart delivery is used for this country.')


def _dest_admins(con, dest):
    ids = {r['user_id'] for r in con.execute("SELECT user_id FROM staff_members WHERE country=%s AND status='active'", (dest,)).fetchall()}
    ids.add(ss.super_id()) if ss.super_id() else None
    return ids


def _own(con, rid):
    return con.execute('SELECT * FROM cross_border_requests WHERE id=%s AND trader_id=%s FOR UPDATE', (rid, g.user['id'])).fetchone()


@bp.post('/api/trader/cross-border/<int:rid>/<action>')
@require_role('trader')
def corridor_self(rid, action):
    data = json_body()
    with db() as con:
        r = _own(con, rid)
        if not r:
            return jsonify(error='Request not found.'), 404
        if action == 'cancel' and r['status'] in ('pending', 'info_needed'):
            con.execute("UPDATE cross_border_requests SET status='cancelled', updated_at=NOW() WHERE id=%s", (rid,))
            return jsonify(message='Request cancelled.')
        if action == 'pause' and r['status'] == 'approved':
            con.execute("UPDATE cross_border_requests SET status='paused', decided_by=NULL, updated_at=NOW() WHERE id=%s", (rid,))
            return jsonify(message='Paused. Shoppers there no longer see your shop. Paid orders still finish.')
        if action == 'resume' and r['status'] == 'paused' and r['decided_by'] is None:
            con.execute("UPDATE cross_border_requests SET status='approved', updated_at=NOW() WHERE id=%s", (rid,))
            return jsonify(message='Selling again.')
        if action == 'answer' and r['status'] == 'info_needed':
            text = ' '.join(str(data.get('message', '')).split())
            if not 10 <= len(text) <= 800:
                return jsonify(error='Write your answer in 10 to 800 characters.'), 400
            con.execute("UPDATE cross_border_requests SET status='pending', plan=LEFT(plan || E'\\n\\nAnswer: ' || %s, 1000), updated_at=NOW(), "
                        "due_at=NOW() + %s * INTERVAL '1 hour' WHERE id=%s", (text, REPLY_HOURS, rid))
            for admin_id in _dest_admins(con, r['dest_country']):
                escrow_service.notify(con, admin_id, 'Cross-border request answered', 'A trader answered your question.', 'admin')
            return jsonify(message='Answer sent.')
    return jsonify(error='That is not possible for this request right now.'), 409


# ====================================================================================== admin side
def _scope(p):
    return ss.country_clause(p, 'r.dest_country')


@bp.get('/api/staff/corridors')
@require_perm('corridor.view')
def list_corridors():
    status = request.args.get('status', 'pending')
    groups = {'pending': ('pending', 'info_needed'), 'approved': ('approved',), 'closed': ('declined', 'paused', 'revoked', 'cancelled')}
    sql_status = '' if status == 'all' else 'AND r.status = ANY(%s)'
    args = [] if status == 'all' else [list(groups.get(status, groups['pending']))]
    cc_sql, cc_args = _scope(g.staff)
    with db() as con:
        names = _names(con)
        rows = con.execute(f"""SELECT r.*, COALESCE(u.store_name, u.username) AS shop, u.country AS origin, u.is_verified,
                                      (SELECT COUNT(*) FROM products p WHERE p.trader_id=u.id AND p.is_active)::int AS products,
                                      (SELECT COUNT(*) FROM mod_actions m WHERE m.trader_id=u.id AND m.strike AND m.status='active')::int AS strikes
                               FROM cross_border_requests r JOIN users u ON u.id=r.trader_id
                               WHERE TRUE {sql_status} {cc_sql} ORDER BY (r.status IN ('pending','info_needed')) DESC, r.created_at DESC LIMIT 200""", args + cc_args).fetchall()
        now = datetime.now(timezone.utc)
        out = [{**_view(r, names), 'shop': r['shop'], 'origin': r['origin'], 'origin_name': names.get(r['origin'], r['origin'].upper()), 'verified': r['is_verified'],
                'products': r['products'], 'strikes': r['strikes'], 'overdue': r['status'] in ('pending',) and r['due_at'] < now} for r in rows]
    return jsonify(requests=out)


@bp.get('/api/staff/corridors/<int:rid>')
@require_perm('corridor.view')
def corridor_detail(rid):
    cc_sql, cc_args = _scope(g.staff)
    with db() as con:
        r = con.execute(f'SELECT r.* FROM cross_border_requests r WHERE r.id=%s {cc_sql}', [rid] + cc_args).fetchone()
        if not r:
            return jsonify(error='Request not found.'), 404
        names = _names(con)
        t = con.execute("""SELECT u.id, COALESCE(u.store_name,u.username) AS shop, u.country, u.is_verified, u.created_at,
                                  (SELECT COUNT(*) FROM orders o JOIN order_items i ON i.order_id=o.id WHERE i.trader_id=u.id AND o.status='Paid')::int AS orders,
                                  (SELECT COUNT(*) FROM disputes d JOIN order_items i ON i.id=d.order_item_id WHERE i.trader_id=u.id)::int AS disputes,
                                  (SELECT COUNT(*) FROM mod_actions m WHERE m.trader_id=u.id AND m.strike AND m.status='active')::int AS strikes,
                                  (SELECT COUNT(*) FROM products p WHERE p.trader_id=u.id AND p.is_active)::int AS products
                           FROM users u WHERE u.id=%s""", (r['trader_id'],)).fetchone()
        pickup = con.execute('SELECT address, city, state, country, contact_name, pickup_notes FROM trader_pickup_addresses WHERE trader_id=%s', (r['trader_id'],)).fetchone()
        history = con.execute("SELECT id, kind, reason, status, created_at FROM mod_actions WHERE kind='corridor' AND ref_id=%s ORDER BY id DESC", (rid,)).fetchall()
    return jsonify(request=_view(r, names), trader={'id': t['id'], 'shop': t['shop'], 'origin': t['country'], 'origin_name': names.get(t['country'], ''), 'verified': t['is_verified'],
                                                   'since': iso(t['created_at']), 'orders': t['orders'], 'disputes': t['disputes'], 'strikes': t['strikes'], 'products': t['products']},
                   pickup=dict(pickup) if pickup else None, history=[{'id': h['id'], 'reason': h['reason'], 'status': h['status'], 'created_at': iso(h['created_at'])} for h in history])


@bp.post('/api/staff/corridors/<int:rid>/decide')
@require_perm('corridor.decide')
def decide_corridor(rid):
    data = json_body()
    decision = str(data.get('decision', ''))
    reason = ' '.join(str(data.get('reason', '')).split())[:600]
    if decision not in ('approve', 'decline', 'ask', 'pause', 'revoke', 'resume'):
        return jsonify(error='Unknown decision.'), 400
    if len(reason) < (10 if decision in ('approve', 'resume') else 20):
        return jsonify(error='Write a reason of at least ' + ('10' if decision in ('approve', 'resume') else '20') + ' characters. The trader reads it.'), 400
    cc_sql, cc_args = _scope(g.staff)
    allowed = {'approve': ('pending',), 'decline': ('pending', 'info_needed'), 'ask': ('pending',), 'pause': ('approved',), 'revoke': ('approved', 'paused'), 'resume': ('paused',)}
    with db() as con:
        r = con.execute(f'SELECT r.* FROM cross_border_requests r WHERE r.id=%s {cc_sql} FOR UPDATE', [rid] + cc_args).fetchone()
        if not r:
            return jsonify(error='Request not found.'), 404
        if r['status'] not in allowed[decision]:
            return jsonify(error=f"You cannot {decision} a request that is {LABEL[r['status']].lower()}."), 409
        trader = con.execute('SELECT id, country, store_name, username FROM users WHERE id=%s', (r['trader_id'],)).fetchone()
        if g.staff['id'] == trader['id']:
            return jsonify(error='You cannot decide your own request.'), 403
        if decision in ('approve', 'resume'):
            blocked = readiness(con, trader['country'], r['dest_country'])
            if blocked:
                return jsonify(error=blocked), 409
        needed = ss.confirm(con, data)
        if needed:
            return needed
        dest_name = _names(con).get(r['dest_country'], r['dest_country'].upper())
        shop = trader['store_name'] or trader['username']
        new = {'approve': 'approved', 'decline': 'declined', 'ask': 'info_needed', 'pause': 'paused', 'revoke': 'revoked', 'resume': 'approved'}[decision]
        action_id = None
        if decision in ('decline', 'pause', 'revoke'):
            action_id = con.execute("INSERT INTO mod_actions(kind, trader_id, product_name, reason, country, created_by, ref_id) VALUES('corridor',%s,%s,%s,%s,%s,%s) RETURNING id",
                                    (trader['id'], f'Selling in {dest_name}', reason, r['dest_country'], g.staff['id'], rid)).fetchone()['id']
        con.execute("UPDATE cross_border_requests SET status=%s, decided_by=%s, decided_at=NOW(), decision_reason=%s, info_request=CASE WHEN %s='ask' THEN %s ELSE info_request END, "
                    "updated_at=NOW() WHERE id=%s", (new, g.staff['id'], reason, decision, reason, rid))
        titles = {'approve': f'You can now sell in {dest_name}', 'decline': f'Your request to sell in {dest_name} was declined', 'ask': f'{dest_name} admins need more information',
                  'pause': f'Selling in {dest_name} was paused', 'revoke': f'Selling in {dest_name} was ended', 'resume': f'Selling in {dest_name} is back on'}
        tail = moderation._appeal_hint(action_id) if action_id else ''
        escrow_service.notify(con, trader['id'], titles[decision], reason + tail, 'settings')
        ss.log(con, g.staff, f'corridor.{decision}', 'member', target_type='corridor', target_id=rid, target_label=f'{shop} → {dest_name}', reason=reason, case_id=action_id,
               impact=decision in ('approve', 'revoke', 'pause'), country=r['dest_country'], before={'status': r['status']}, after={'status': new})
    return jsonify(message={'approve': 'Approved. Shoppers in that country can now see the shop.', 'decline': 'Declined. The trader was told why.', 'ask': 'Question sent to the trader.',
                            'pause': 'Paused.', 'revoke': 'Revoked.', 'resume': 'Selling again.'}[decision])


# ---------------------------------------------------------------------------------------------- delivery price cards
def _minor(raw, currency, allow_blank=False):
    if allow_blank and str(raw or '').strip() == '':
        return None
    try:
        value = Decimal(str(raw).replace(',', ''))
    except InvalidOperation:
        raise ValueError('Enter amounts as numbers.')
    if value < 0 or value > Decimal('100000000'):
        raise ValueError('An amount is out of range.')
    return cc.to_minor(value, currency)


@bp.get('/api/staff/delivery-rates')
@require_perm('corridor.view')
def list_rates():
    cc_sql, cc_args = ss.country_clause(g.staff, 'r.dest_country')
    with db() as con:
        names = _names(con)
        cur = {r['country']: r['currency'] for r in con.execute('SELECT country, currency FROM country_settings').fetchall()}
        rows = con.execute(f'SELECT r.* FROM cross_border_rates r WHERE TRUE {cc_sql} ORDER BY dest_country, origin_country', cc_args).fetchall()
        launched = [r['country'] for r in con.execute('SELECT country FROM country_settings WHERE launched ORDER BY country').fetchall()]
    dests = [g.staff['country']] if g.staff['country'] else launched
    out = [{'dest': r['dest_country'], 'origin': r['origin_country'], 'dest_name': names.get(r['dest_country'], ''), 'origin_name': names.get(r['origin_country'], ''),
            'currency': cur.get(r['dest_country'], ''), 'base_fee': float(cc.minor_to_major(r['base_fee_minor'], cur.get(r['dest_country'], 'NGN'))),
            'per_item': float(cc.minor_to_major(r['per_item_minor'], cur.get(r['dest_country'], 'NGN'))), 'per_kg': float(cc.minor_to_major(r['per_kg_minor'], cur.get(r['dest_country'], 'NGN'))),
            'free_over': None if r['free_over_minor'] is None else float(cc.minor_to_major(r['free_over_minor'], cur.get(r['dest_country'], 'NGN'))),
            'eta_min': r['eta_min_days'], 'eta_max': r['eta_max_days'], 'max_kg': float(r['max_kg'])} for r in rows]
    return jsonify(rates=out, dests=[{'code': c, 'name': names.get(c, c.upper()), 'currency': cur.get(c, '')} for c in dests],
                   origins=[{'code': c, 'name': names.get(c, c.upper())} for c in launched], can_edit='rates.manage' in g.staff['perms'])


@bp.put('/api/staff/delivery-rates/<dest>/<origin>')
@require_perm('rates.manage')
def save_rate(dest, origin):
    dest, origin = cc.valid_code(dest), cc.valid_code(origin)
    data = json_body()
    if not dest or not origin or dest == origin:
        return jsonify(error='Choose two different countries.'), 400
    if not ss.can_see_country(g.staff, dest):
        return jsonify(error='You can only set prices for deliveries into your own country.'), 403
    with db() as con:
        d, o = cc.country_row(con, dest), cc.country_row(con, origin)
        if not d or not o:
            return jsonify(error='Unknown country.'), 404
        try:
            base, per_item, per_kg = _minor(data.get('base_fee'), d['currency']), _minor(data.get('per_item', 0), d['currency']), _minor(data.get('per_kg', 0), d['currency'])
            free = _minor(data.get('free_over'), d['currency'], allow_blank=True)
            eta_min, eta_max, max_kg = int(data.get('eta_min', 5)), int(data.get('eta_max', 10)), Decimal(str(data.get('max_kg', 30)))
        except (ValueError, InvalidOperation, TypeError) as error:
            return jsonify(error=str(error) or 'Check the numbers you entered.'), 400
        if not (1 <= eta_min <= eta_max <= 90) or not (Decimal('0.1') <= max_kg <= 1000):
            return jsonify(error='Delivery time must be 1 to 90 days (shortest first) and the weight limit 0.1 to 1,000 kg.'), 400
        needed = ss.confirm(con, data)
        if needed:
            return needed
        old = con.execute('SELECT * FROM cross_border_rates WHERE dest_country=%s AND origin_country=%s', (dest, origin)).fetchone()
        con.execute("""INSERT INTO cross_border_rates(dest_country, origin_country, base_fee_minor, per_item_minor, per_kg_minor, free_over_minor, eta_min_days, eta_max_days, max_kg, updated_by, updated_at)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW()) ON CONFLICT (dest_country, origin_country) DO UPDATE SET base_fee_minor=EXCLUDED.base_fee_minor,
                       per_item_minor=EXCLUDED.per_item_minor, per_kg_minor=EXCLUDED.per_kg_minor, free_over_minor=EXCLUDED.free_over_minor, eta_min_days=EXCLUDED.eta_min_days,
                       eta_max_days=EXCLUDED.eta_max_days, max_kg=EXCLUDED.max_kg, updated_by=EXCLUDED.updated_by, updated_at=NOW()""",
                    (dest, origin, base, per_item, per_kg, free, eta_min, eta_max, max_kg, g.staff['id']))
        ss.log(con, g.staff, 'delivery.rate', 'finance', target_type='country', target_label=f'{origin.upper()} → {dest.upper()}', impact=True, country=dest,
               before={'base_fee_minor': old['base_fee_minor'], 'per_kg_minor': old['per_kg_minor']} if old else None, after={'base_fee_minor': base, 'per_kg_minor': per_kg, 'per_item_minor': per_item})
    return jsonify(message='Delivery prices saved.')


# ---------------------------------------------------------------------------------------------- the price a buyer pays for cross-border delivery
def delivery_quote_minor(con, origin, dest, item_count, weight_kg, items_total_dest_minor):
    """Delivery cost in the destination currency's minor units for one shipment, or (None, reason). Uses the destination admins' price card."""
    card = con.execute('SELECT * FROM cross_border_rates WHERE dest_country=%s AND origin_country=%s', (dest, origin)).fetchone()
    if not card:
        return None, 'Delivery into your country is not available from that shop yet.'
    if Decimal(str(weight_kg)) > card['max_kg']:
        return None, f"That parcel is heavier than the {card['max_kg']} kg limit for delivery into your country."
    if card['free_over_minor'] is not None and items_total_dest_minor >= card['free_over_minor']:
        fee = 0
    else:
        extra_kg = max(0, int(Decimal(str(weight_kg)).to_integral_value(rounding=ROUND_CEILING)) - 1)     # a started kilo counts as a kilo
        fee = card['base_fee_minor'] + card['per_item_minor'] * max(0, item_count - 1) + card['per_kg_minor'] * extra_kg
    return {'fee_minor': int(fee), 'eta_min': card['eta_min_days'], 'eta_max': card['eta_max_days']}, None


# ---------------------------------------------------------------------------------------------- price cards for deliveries inside one country
# Nigeria keeps its distance engine. Every other country can have ONE card (set by that country's admins) that replaces each
# trader's own flat fee for shops in that country. A trader who chose free delivery stays free. No card = the trader's flat fee.
def _domestic_out(r, currency):
    f = lambda v: None if v is None else float(cc.minor_to_major(v, currency))
    return {'country': r['country'], 'currency': currency, 'enabled': r['enabled'], 'base_fee': f(r['base_fee_minor']), 'per_item': f(r['per_item_minor']),
            'per_kg': f(r['per_kg_minor']), 'free_over': f(r['free_over_minor']), 'eta_min': r['eta_min_days'], 'eta_max': r['eta_max_days'], 'max_kg': float(r['max_kg'])}


@bp.get('/api/staff/domestic-rates')
@require_perm('corridor.view')
def list_domestic_rates():
    cc_sql, cc_args = ss.country_clause(g.staff, 'cs.country')
    with db() as con:
        rows = con.execute(f"SELECT cs.country, cs.name, cs.currency FROM country_settings cs WHERE cs.launched AND cs.country<>'ng' {cc_sql or ''} ORDER BY cs.name", cc_args if cc_sql else ()).fetchall()
        cards = {r['country']: r for r in con.execute('SELECT * FROM domestic_delivery_rates').fetchall()}
    out = []
    for r in rows:
        card = cards.get(r['country'])
        out.append({'country': r['country'], 'name': r['name'], 'currency': r['currency'], 'card': _domestic_out(card, r['currency']) if card else None})
    return jsonify(countries=out, can_edit='rates.manage' in g.staff['perms'])


@bp.put('/api/staff/domestic-rates/<code>')
@require_perm('rates.manage')
def save_domestic_rate(code):
    code = cc.valid_code(code) or ''
    data = json_body()
    if not code or code == 'ng':
        return jsonify(error="Nigeria's delivery prices come from the distance engine, not a price card."), 400
    if not ss.can_see_country(g.staff, code):
        return jsonify(error='You can only set prices for your own country.'), 403
    with db() as con:
        row = cc.country_row(con, code)
        if not row or not row['launched']:
            return jsonify(error='That country is not open yet.'), 404
        currency = row['currency']
        try:
            base, per_item, per_kg = _minor(data.get('base_fee'), currency), _minor(data.get('per_item', 0), currency), _minor(data.get('per_kg', 0), currency)
            free = _minor(data.get('free_over'), currency, allow_blank=True)
            eta_min, eta_max, max_kg = int(data.get('eta_min', 1)), int(data.get('eta_max', 5)), Decimal(str(data.get('max_kg', 30)))
        except (ValueError, InvalidOperation, TypeError) as error:
            return jsonify(error=str(error) or 'Check the numbers you entered.'), 400
        if not (1 <= eta_min <= eta_max <= 60) or not (Decimal('0.1') <= max_kg <= 1000):
            return jsonify(error='Delivery time must be 1 to 60 days (shortest first) and the weight limit 0.1 to 1,000 kg.'), 400
        enabled = bool(data.get('enabled'))
        needed = ss.confirm(con, data)
        if needed:
            return needed
        old = con.execute('SELECT * FROM domestic_delivery_rates WHERE country=%s', (code,)).fetchone()
        con.execute("""INSERT INTO domestic_delivery_rates(country, base_fee_minor, per_item_minor, per_kg_minor, free_over_minor, eta_min_days, eta_max_days, max_kg, enabled, updated_by, updated_at)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW()) ON CONFLICT (country) DO UPDATE SET base_fee_minor=EXCLUDED.base_fee_minor, per_item_minor=EXCLUDED.per_item_minor,
                       per_kg_minor=EXCLUDED.per_kg_minor, free_over_minor=EXCLUDED.free_over_minor, eta_min_days=EXCLUDED.eta_min_days, eta_max_days=EXCLUDED.eta_max_days,
                       max_kg=EXCLUDED.max_kg, enabled=EXCLUDED.enabled, updated_by=EXCLUDED.updated_by, updated_at=NOW()""",
                    (code, base, per_item, per_kg, free, eta_min, eta_max, max_kg, enabled, g.staff['id']))
        ss.log(con, g.staff, 'delivery.domestic_rate', 'finance', target_type='country', target_label=row['name'], impact=True, country=code,
               before={'enabled': old['enabled'], 'base_fee_minor': old['base_fee_minor']} if old else None, after={'enabled': enabled, 'base_fee_minor': base, 'per_kg_minor': per_kg, 'per_item_minor': per_item})
    cc.refresh_tables()
    return jsonify(message='Delivery prices saved.' if enabled else 'Saved. The card is switched off, so traders\' own fees apply.')


def domestic_fees(con, country, shop_fee, product_lines, offer_lines, deal_lines, product_rows, skip=()):
    """Replace each shop's flat fee with the country's price card. Returns (new shop_fee, eta or None). Raises ValueError(message) for an over-limit parcel."""
    if not country or country == 'ng':
        return shop_fee, None
    card = con.execute('SELECT * FROM domestic_delivery_rates WHERE country=%s AND enabled', (country,)).fetchone()
    if not card:
        return shop_fee, None
    per_shop = {}
    def shop(tid):
        return per_shop.setdefault(tid, {'units': 0, 'kg': Decimal('0'), 'total': Decimal('0')})
    for row, qty in product_lines:
        w = con.execute('SELECT ship_weight_kg FROM products WHERE id=%s', (row['id'],)).fetchone()['ship_weight_kg']
        s = shop(row['trader_id']); s['units'] += qty; s['kg'] += Decimal(str(w if w is not None else 0.5)) * qty; s['total'] += row['price'] * qty
    for offer, qty in offer_lines:
        prow = product_rows[offer['product_id']]
        s = shop(prow['trader_id']); s['units'] += qty; s['kg'] += Decimal('0.5') * qty; s['total'] += min(offer['amount'], prow['price']) * qty
    for row, qty in deal_lines:
        s = shop(row['trader_id']); s['units'] += qty; s['kg'] += Decimal('0.5') * qty; s['total'] += row['price'] * qty
    out = dict(shop_fee)
    names = {r['id']: (r['store_name'] or r['username']) for r in con.execute('SELECT id, store_name, username FROM users WHERE id = ANY(%s)', (list(per_shop),)).fetchall()}
    currency = cc.country_row(con, country)['currency']
    for tid, s in per_shop.items():
        if tid in skip or Decimal(str(shop_fee.get(tid, 0))) <= 0:
            continue                              # the trader offers free delivery: the card never overrides that
        if s['kg'] > card['max_kg']:
            raise ValueError(f"The parcel from {names.get(tid, 'a shop')} is heavier than the {card['max_kg']} kg delivery limit. Please split it into separate orders.")
        if card['free_over_minor'] is not None and cc.to_minor(s['total'], currency) >= card['free_over_minor']:
            fee = 0
        else:
            fee = card['base_fee_minor'] + card['per_item_minor'] * max(0, s['units'] - 1) + card['per_kg_minor'] * max(0, int(s['kg'].to_integral_value(rounding=ROUND_CEILING)) - 1)
        out[tid] = cc.minor_to_major(int(fee), currency)
    return out, (card['eta_min_days'], card['eta_max_days'])
