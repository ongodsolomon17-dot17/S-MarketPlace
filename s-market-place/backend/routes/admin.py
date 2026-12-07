"""The marketplace owner's tools: money overview, disputes, and paying traders out.

Only accounts listed in the ADMIN_USER_IDS environment variable can use these routes.
"""

import hashlib
import secrets
from flask import Blueprint, current_app, g, jsonify, request
import config
import payment_service
import escrow_service
from auth import require_admin
from database import db
from helpers import (TOO_MANY_MESSAGE, iso, json_body, too_many_requests)
from routes.delivery import DISPUTE_REASONS
from werkzeug.security import check_password_hash
import mfa_service

bp = Blueprint('admin', __name__)


@bp.post('/api/admin/mfa/setup')
@require_admin(allow_setup=True)
def setup_admin_mfa():

    data = json_body()
    password = str(data.get('password', ''))

    with db() as con:
        user = con.execute(
            'SELECT email, password_hash FROM users WHERE id=%s',
            (g.user['id'],)
        ).fetchone()

    if not user or not check_password_hash(user['password_hash'], password):
        return jsonify(error='Your password is incorrect.'), 401

    secret = mfa_service.new_totp_secret()
    encrypted_secret = mfa_service.encrypt_secret(secret)

    with db() as con:
        row = con.execute(
            """INSERT INTO admin_mfa
                   (admin_user_id, pending_secret_encrypted,
                    pending_secret_expires_at, updated_at)
               VALUES (%s, %s, NOW() + INTERVAL '10 minutes', NOW())
               ON CONFLICT (admin_user_id) DO UPDATE
                   SET pending_secret_encrypted = EXCLUDED.pending_secret_encrypted,
                       pending_secret_expires_at = EXCLUDED.pending_secret_expires_at,
                       updated_at = NOW()
                   WHERE admin_mfa.enabled_at IS NULL
               RETURNING admin_user_id""",
            (g.user['id'], encrypted_secret)
        ).fetchone()

    if not row:
        return jsonify(error='Authenticator MFA is already enabled for this admin.'), 409

    return jsonify(
        message='Scan this setup link in your authenticator app, then verify a code to finish setup.',
        provisioning_uri=mfa_service.provisioning_uri(secret, user['email'])
    )

@bp.post('/api/admin/mfa/verify-setup')
@require_admin(allow_setup=True)
def verify_admin_mfa_setup():
    if too_many_requests(f'admin-mfa-setup:{g.user["id"]}', 10, 600):
        return jsonify(error=TOO_MANY_MESSAGE), 429

    data = json_body()
    code = str(data.get('code', '')).strip()

    with db() as con:
        pending = con.execute(
            """SELECT pending_secret_encrypted
               FROM admin_mfa
               WHERE admin_user_id=%s
                 AND enabled_at IS NULL
                 AND pending_secret_expires_at > NOW()""",
            (g.user['id'],)
        ).fetchone()

    if not pending or not pending['pending_secret_encrypted']:
        return jsonify(error='Your setup link expired. Start MFA setup again.'), 400

    secret = mfa_service.decrypt_secret(pending['pending_secret_encrypted'])
    matched_step = mfa_service.matching_totp_step(secret, code)

    if matched_step is None:
        return jsonify(error='That code is invalid or expired. Try the current code in your authenticator app.'), 400

    with db() as con:
        enabled = con.execute(
            """UPDATE admin_mfa
               SET secret_encrypted = pending_secret_encrypted,
                   pending_secret_encrypted = NULL,
                   pending_secret_expires_at = NULL,
                   enabled_at = NOW(),
                   last_used_step = %s,
                   updated_at = NOW()
               WHERE admin_user_id = %s
                 AND enabled_at IS NULL
                 AND pending_secret_expires_at > NOW()
               RETURNING admin_user_id""",
            (matched_step, g.user['id'])
        ).fetchone()

    if not enabled:
        return jsonify(error='Setup expired or already completed. Start again if MFA is not enabled.'), 409

    return jsonify(message='Authenticator MFA is now enabled for this admin account.')

@bp.post('/api/admin/mfa/recovery-codes')
@require_admin
def create_admin_mfa_recovery_codes():
    if too_many_requests(f'admin-mfa-recovery:{g.user["id"]}', 5, 600):
        return jsonify(error=TOO_MANY_MESSAGE), 429

    data = json_body()
    password = str(data.get('password', ''))
    code = str(data.get('code', '')).strip()

    with db() as con:
        row = con.execute(
            """SELECT u.password_hash, m.secret_encrypted, m.last_used_step
               FROM users u
               JOIN admin_mfa m ON m.admin_user_id = u.id
               WHERE u.id=%s AND m.enabled_at IS NOT NULL""",
            (g.user['id'],)
        ).fetchone()

    if not row or not check_password_hash(row['password_hash'], password):
        return jsonify(error='Your password is incorrect or authenticator MFA is not enabled.'), 401

    secret = mfa_service.decrypt_secret(row['secret_encrypted'])
    matched_step = mfa_service.matching_totp_step(secret, code)

    if matched_step is None or matched_step <= row['last_used_step']:
        return jsonify(error='Enter a fresh code from your authenticator app.'), 401

    with db() as con:
        accepted = con.execute(
            """UPDATE admin_mfa
               SET last_used_step=%s, updated_at=NOW()
               WHERE admin_user_id=%s
                 AND enabled_at IS NOT NULL
                 AND last_used_step < %s
               RETURNING admin_user_id""",
            (matched_step, g.user['id'], matched_step)
        ).fetchone()

        if not accepted:
            return jsonify(error='That authenticator code was already used. Enter the current code.'), 401

        codes = [secrets.token_hex(8).upper() for _ in range(10)]

        con.execute(
            'DELETE FROM admin_mfa_recovery_codes WHERE admin_user_id=%s AND used_at IS NULL',
            (g.user['id'],)
        )

        for recovery_code in codes:
            code_hash = hashlib.sha256(recovery_code.encode('ascii')).hexdigest()
            con.execute(
                'INSERT INTO admin_mfa_recovery_codes(admin_user_id, code_hash) VALUES(%s, %s)',
                (g.user['id'], code_hash)
            )

    return jsonify(
        message='Save these recovery codes somewhere private. Each code can be used once.',
        recovery_codes=codes
    )

@bp.get('/api/admin/overview')
@require_admin
def overview():
    """Where all the money is, so it can be matched against the Paystack balance.
    The heavy totals are cached for 60 seconds (add ?fresh=1 to recalculate); the counters are always live."""
    import time
    with db() as con:
        cached = _overview_cache.get('sales')
        if cached and time.monotonic() - cached[0] < 60 and not request.args.get('fresh'):
            sales, paid = cached[1], cached[2]
        else:
            sales, paid = _overview_totals(con)
            _overview_cache['sales'] = (time.monotonic(), sales, paid)
        waiting = con.execute("SELECT COUNT(*) AS n FROM payouts WHERE status='requested'").fetchone()['n']
        open_disputes = con.execute("SELECT COUNT(*) AS n FROM disputes WHERE status='open'").fetchone()['n']
        con2_reports = con.execute("SELECT COUNT(*) AS n FROM product_reports WHERE status='open'").fetchone()['n']
    return jsonify(
        held_in_escrow=float(sales['held']), disputed=float(sales['disputed']),
        owed_to_traders=float(sales['released'] - paid),          # released to traders but not yet paid out
        paid_out=float(paid), commission_earned=float(sales['commission_earned']),
        payouts_waiting=waiting, open_disputes=open_disputes,
        open_reports=con2_reports)


_overview_cache = {}


def _overview_totals(con):
    if True:
        sales = con.execute(
            """SELECT COALESCE(SUM(seller_amount + commission) FILTER (WHERE escrow_status = 'held'), 0)     AS held,
                      COALESCE(SUM(seller_amount + commission) FILTER (WHERE escrow_status = 'disputed'), 0) AS disputed,
                      COALESCE(SUM(commission) FILTER (WHERE escrow_status = 'released'), 0)                 AS commission_earned,
                      COALESCE(SUM(seller_amount) FILTER (WHERE escrow_status = 'released'), 0)              AS released
               FROM order_items""").fetchone()
        paid = con.execute("SELECT COALESCE(SUM(amount), 0) AS paid FROM payouts WHERE status = 'paid'").fetchone()['paid']
    return sales, paid


@bp.get('/api/admin/subscription-plans')
@require_admin
def subscription_plans():
    with db() as con:
        rows = con.execute(
            'SELECT plan, price_ngn FROM trader_subscription_plans ORDER BY plan'
        ).fetchall()

    return jsonify(plans={row['plan']: row['price_ngn'] for row in rows})


@bp.patch('/api/admin/subscription-plans')
@require_admin
def update_subscription_plan():
    if not config.PAYSTACK_SECRET_KEY:
        return jsonify(
            error='Paystack is not configured yet, so the subscription price was not changed.'
        ), 503

    data = json_body()
    plan = str(data.get('plan', '')).strip()

    if plan not in ('monthly', 'yearly'):
        return jsonify(error='Choose monthly or yearly.'), 400

    try:
        price = int(data.get('price_ngn'))
    except (TypeError, ValueError):
        return jsonify(error='Enter a whole-number price in naira.'), 400

    if not 1 <= price <= 100_000_000:
        return jsonify(error='Enter a price between ₦1 and ₦100,000,000.'), 400

    with db() as con:
        current = con.execute(
            """SELECT price_ngn, paystack_plan_code
               FROM trader_subscription_plans
               WHERE plan=%s
               FOR UPDATE""",
            (plan,)
        ).fetchone()

        if not current:
            return jsonify(error='That subscription plan was not found.'), 404

        try:
            plan_code = payment_service.paystack_sync_subscription_plan(
                plan,
                price,
                current['paystack_plan_code']
            )
        except Exception:
            current_app.logger.exception('Could not sync subscription plan with Paystack.')
            return jsonify(
                error='Could not sync the plan with Paystack, so the price was not changed.'
            ), 502

        row = con.execute(
            """UPDATE trader_subscription_plans
               SET price_ngn=%s, paystack_plan_code=%s, updated_at=NOW()
               WHERE plan=%s
               RETURNING plan, price_ngn""",
            (price, plan_code, plan)
        ).fetchone()

        con.execute(
            """INSERT INTO admin_audit_log
                   (admin_user_id, action, target_type, details)
               VALUES (
                   %s,
                   'subscription_price_updated',
                   'subscription_plan',
                   jsonb_build_object(
                       'plan', %s,
                       'old_price_ngn', %s,
                       'new_price_ngn', %s
                   )
               )""",
            (g.user['id'], plan, current['price_ngn'], row['price_ngn'])
        )

    return jsonify(plan=row['plan'], price_ngn=row['price_ngn'])


# ----------------------------------------------------------------------------- disputes
def _page_args(default=20):
    """?page=2 -> (2, rows per page). Bad input falls back to page 1."""
    raw = request.args.get('page', '1')
    return (int(raw) if raw.isdigit() and 0 < int(raw) < 100000 else 1), default


@bp.get('/api/admin/disputes')
@require_admin
def list_disputes():
    from helpers import like_term
    page, per = _page_args()
    where, args = [], []
    status = request.args.get('status', '')
    if status in ('open', 'released', 'refunded'):
        where.append('d.status = %s'); args.append(status)
    q = request.args.get('q', '').strip()
    if q:
        term = like_term(q[:80])
        where.append('(oi.product_name ILIKE %s OR o.shipping_name ILIKE %s OR t.store_name ILIKE %s OR d.details ILIKE %s OR oi.order_id::text = %s)')
        args += [term, term, term, term, q.lstrip('#')]
    with db() as con:
        rows = con.execute(
            """SELECT d.id, d.order_item_id, d.reason_type, d.details, d.photo1, d.photo2, d.status, d.admin_note, d.created_at, d.assigned_to, au.first_name AS assigned_name,
                      oi.product_name, oi.quantity, oi.unit_price, oi.order_id, oi.seller_amount, oi.commission,
                      o.shipping_name AS buyer_name, o.shipping_phone AS buyer_phone, t.store_name
               FROM disputes d JOIN order_items oi ON oi.id = d.order_item_id JOIN orders o ON o.id = oi.order_id
               LEFT JOIN users t ON t.id = oi.trader_id LEFT JOIN users au ON au.id = d.assigned_to
               """ + ('WHERE ' + ' AND '.join(where) if where else '') + """
               ORDER BY (d.status = 'open') DESC, d.id DESC LIMIT %s OFFSET %s""", (*args, per + 1, (page - 1) * per)).fetchall()
    return jsonify(has_more=len(rows) > per, page=page, staff=_staff_list(), disputes=[{**dict(r), 'reason': DISPUTE_REASONS.get(r['reason_type'], r['reason_type']),
                              'unit_price': float(r['unit_price']), 'amount': float(r['seller_amount'] + r['commission']),
                              'seller_amount': float(r['seller_amount']), 'commission': float(r['commission']),
                              'created_at': iso(r['created_at'])} for r in rows[:per]])


def _staff_list():
    """The people who can be given a dispute: every account listed in ADMIN_USER_IDS."""
    with db() as con:
        rows = con.execute('SELECT id, first_name, username FROM users WHERE id = ANY(%s) ORDER BY id', (sorted(config.ADMIN_USER_IDS),)).fetchall()
    return [{'id': r['id'], 'name': r['first_name'] or r['username']} for r in rows]


@bp.post('/api/admin/disputes/<int:dispute_id>/assign')
@require_admin
def assign_dispute(dispute_id):
    """Give an open dispute to one staff member (or null to un-assign) so two people never work on the same case."""
    raw = json_body().get('admin_id')
    admin_id = None if raw in (None, '', 0) else raw
    if admin_id is not None and (not isinstance(admin_id, int) or admin_id not in config.ADMIN_USER_IDS):
        return jsonify(error='Choose one of the admin team.'), 400
    with db() as con:
        row = con.execute("UPDATE disputes SET assigned_to=%s WHERE id=%s AND status='open' RETURNING id", (admin_id, dispute_id)).fetchone()
        if not row:
            return jsonify(error='This dispute is not open.'), 404
        if admin_id and admin_id != g.user['id']:
            escrow_service.notify(con, admin_id, 'A dispute was assigned to you', f'Dispute #{dispute_id} needs your decision.', 'admin')
    return jsonify(message='Assigned.' if admin_id else 'Un-assigned.')


@bp.get('/api/admin/product-reports')
@require_admin
def list_product_reports():
    """Moderation queue: products that shoppers reported."""
    from routes.growth import REPORT_REASONS
    page, per = _page_args()
    status = request.args.get('status', 'open')
    where, args = '', []
    if status in ('open', 'resolved', 'dismissed'):
        where, args = 'WHERE r.status = %s', [status]
    with db() as con:
        rows = con.execute(
            f"""SELECT r.id, r.status, r.reason, r.details, r.created_at, r.resolution, p.id AS product_id, p.name AS product_name, p.is_active,
                       t.store_name, t.username AS trader_username,
                       (SELECT COUNT(*) FROM product_reports x WHERE x.product_id = r.product_id)::int AS report_count
                FROM product_reports r JOIN products p ON p.id = r.product_id JOIN users t ON t.id = p.trader_id
                {where} ORDER BY (r.status='open') DESC, r.id DESC LIMIT %s OFFSET %s""", (*args, per + 1, (page - 1) * per)).fetchall()
    return jsonify(has_more=len(rows) > per, page=page, reports=[{**dict(r), 'reason_label': REPORT_REASONS.get(r['reason'], r['reason']),
                                                                 'created_at': iso(r['created_at'])} for r in rows[:per]])


@bp.post('/api/admin/product-reports/<int:report_id>/resolve')
@require_admin
def resolve_product_report(report_id):
    action = str(json_body().get('action', ''))
    if action not in ('dismiss', 'hide'):
        return jsonify(error='Choose dismiss or hide the product.'), 400
    with db() as con:
        report = con.execute("UPDATE product_reports SET status=%s, resolution=%s, resolved_at=NOW() WHERE id=%s AND status='open' RETURNING product_id",
                             ('dismissed' if action == 'dismiss' else 'resolved', action, report_id)).fetchone()
        if not report:
            return jsonify(error='This report is not open.'), 404
        if action == 'hide':
            product = con.execute('UPDATE products SET is_paused=TRUE, is_active=FALSE WHERE id=%s RETURNING name, trader_id', (report['product_id'],)).fetchone()
            if product:
                escrow_service.notify(con, product['trader_id'], 'A product was hidden', f"{product['name']} was hidden after a report. Contact support if you think this is a mistake.", 'trader-dashboard')
    return jsonify(message='Report closed.' + (' The product was hidden.' if action == 'hide' else ''))


@bp.post('/api/admin/disputes/<int:dispute_id>/resolve')
@require_admin
def resolve_dispute(dispute_id):
    """Decide a dispute: "release" pays the trader; "refund" sides with the buyer (refund them in the Paystack dashboard)."""
    data = json_body()
    decision, note = str(data.get('decision', '')), str(data.get('note', '')).strip()[:500]
    if decision not in ('release', 'refund'):
        return jsonify(error='Choose release or refund.'), 400
    with db() as con:
        dispute = con.execute('SELECT id, order_item_id, buyer_id, status FROM disputes WHERE id=%s FOR UPDATE', (dispute_id,)).fetchone()
        if not dispute or dispute['status'] != 'open':
            return jsonify(error='This dispute is not open.'), 404
        if decision == 'release':
            escrow_service.release_item(con, dispute['order_item_id'])
        else:
            escrow_service.refund_item(con, dispute['order_item_id'])
            refund_amount = escrow_service.refund_due(con, dispute['order_item_id'])
        _overview_cache.clear()
        con.execute('UPDATE disputes SET status=%s, admin_note=%s, resolved_at=NOW() WHERE id=%s',
                    ('released' if decision == 'release' else 'refunded', note, dispute_id))
        outcome = ('the seller was paid.' if decision == 'release' else 'you will be refunded.')
        escrow_service.notify(con, dispute['buyer_id'], 'Your report was reviewed', f'Decision: {outcome} {note}'.strip(), 'orders')
    return jsonify(message='Dispute resolved.' + (f' Remember to refund the buyer {float(refund_amount):,.2f} naira in your Paystack dashboard (delivery fee is included only when none of the shop\'s other items in that order are being paid).' if decision == 'refund' else ''))


# ----------------------------------------------------------------------------- payouts
@bp.get('/api/admin/payouts')
@require_admin
def list_payouts():
    from helpers import like_term
    page, per = _page_args()
    where, args = [], []
    status = request.args.get('status', '')
    if status in ('requested', 'paid', 'rejected'):
        where.append('p.status = %s'); args.append(status)
    q = request.args.get('q', '').strip()
    if q:
        term = like_term(q[:80])
        where.append('(u.store_name ILIKE %s OR u.username ILIKE %s OR p.account_name ILIKE %s OR p.account_number ILIKE %s OR p.reference ILIKE %s)')
        args += [term] * 5
    with db() as con:
        rows = con.execute(
            """SELECT p.id, p.amount, p.status, p.bank_name, p.account_number, p.account_name, p.reference, p.note, p.created_at,
                      p.resolved_at, u.store_name, u.username
               FROM payouts p JOIN users u ON u.id = p.trader_id
               """ + ('WHERE ' + ' AND '.join(where) if where else '') + """
               ORDER BY (p.status = 'requested') DESC, p.id DESC LIMIT %s OFFSET %s""", (*args, per + 1, (page - 1) * per)).fetchall()
    return jsonify(has_more=len(rows) > per, page=page,
                   payouts=[{**dict(r), 'amount': float(r['amount']), 'created_at': iso(r['created_at']), 'resolved_at': iso(r['resolved_at'])}
                            for r in rows[:per]])


def _finish_payout(payout_id, status, reference, note, title, body):
    with db() as con:
        _overview_cache.clear()
        payout = con.execute("UPDATE payouts SET status=%s, reference=%s, note=%s, resolved_at=NOW() "
                             "WHERE id=%s AND status='requested' RETURNING trader_id, amount", (status, reference, note, payout_id)).fetchone()
        if not payout:
            return jsonify(error='This payout is not waiting.'), 404
        escrow_service.notify(con, payout['trader_id'], title, body.format(amount=escrow_service.naira(payout['amount'])), 'trader-dashboard')
    return jsonify(message='Payout updated.')


@bp.post('/api/admin/payouts/<int:payout_id>/paid')
@require_admin
def mark_payout_paid(payout_id):
    """Record that you have sent the money to the trader's bank account."""
    reference = str((json_body()).get('reference', '')).strip()[:120]
    return _finish_payout(payout_id, 'paid', reference, '', 'Payout sent', '{amount} was sent to your bank account.')


@bp.post('/api/admin/payouts/<int:payout_id>/reject')
@require_admin
def reject_payout(payout_id):
    """Refuse a payout request; the money goes back to the trader's available balance."""
    note = str((json_body()).get('note', '')).strip()[:500]
    return _finish_payout(payout_id, 'rejected', '', note, 'Payout request declined',
                          'Your request for {amount} was declined' + (f': {note}' if note else '.'))


# ----------------------------------------------------------------------------- verified traders
@bp.get('/api/admin/traders')
@require_admin
def admin_traders():
    """Find traders by shop name, username, email or name, to give or remove the Verified badge."""
    from helpers import like_term
    term = like_term(request.args.get('q', '').strip())
    page, per = _page_args()
    with db() as con:
        rows = con.execute(
            """SELECT u.id, u.username, u.email, u.first_name, u.last_name, u.store_name, u.profile_image,
                      u.is_verified, u.verified_at, u.created_at,
                      (SELECT COUNT(*) FROM products p WHERE p.trader_id = u.id AND p.deleted_at IS NULL)::int AS products,
                      (SELECT ROUND(AVG(stars)::numeric, 1) FROM trader_ratings r WHERE r.trader_id = u.id) AS rating,
                      (SELECT COUNT(*) FROM trader_ratings r WHERE r.trader_id = u.id)::int AS rating_count
               FROM users u
               WHERE u.role = 'trader' AND (u.store_name ILIKE %s OR u.username ILIKE %s OR u.email ILIKE %s
                                            OR u.first_name ILIKE %s OR u.last_name ILIKE %s)
               ORDER BY u.is_verified DESC, u.store_name, u.id LIMIT %s OFFSET %s""",
            (term, term, term, term, term, per + 1, (page - 1) * per)).fetchall()
    return jsonify(has_more=len(rows) > per, page=page, traders=[{**dict(r), 'rating': float(r['rating']) if r['rating'] is not None else None,
                             'verified_at': iso(r['verified_at']), 'created_at': iso(r['created_at'])} for r in rows[:per]])


@bp.get('/api/admin/subscriptions')
@require_admin
def admin_subscriptions():
    """Every trader's subscription: filter by status, search by shop, page through."""
    from helpers import like_term
    page, per = _page_args()
    where, args = ["u.role = 'trader'"], []
    status = request.args.get('status', '')
    if status in ('trial', 'active', 'expired', 'cancelled'):
        where.append('s.status = %s'); args.append(status)
    q = request.args.get('q', '').strip()
    if q:
        term = like_term(q[:80])
        where.append('(u.store_name ILIKE %s OR u.username ILIKE %s OR u.email ILIKE %s)'); args += [term] * 3
    with db() as con:
        counts = {r['status']: r['n'] for r in con.execute('SELECT status, COUNT(*)::int n FROM trader_subscriptions GROUP BY status').fetchall()}
        rows = con.execute("""SELECT u.id, u.username, u.email, u.store_name, s.status, s.plan, s.trial_ends_at, s.current_period_ends_at, s.auto_renew
                              FROM trader_subscriptions s JOIN users u ON u.id = s.trader_id WHERE """ + ' AND '.join(where) + """
                              ORDER BY u.id DESC LIMIT %s OFFSET %s""", (*args, per + 1, (page - 1) * per)).fetchall()
    return jsonify(has_more=len(rows) > per, page=page, counts=counts,
                   subscriptions=[{**dict(r), 'trial_ends_at': iso(r['trial_ends_at']), 'current_period_ends_at': iso(r['current_period_ends_at'])} for r in rows[:per]])


@bp.post('/api/admin/traders/<int:trader_id>/verify')
@require_admin
def admin_verify_trader(trader_id):
    """Give (verified: true) or remove (verified: false) a trader's Verified badge. The change is logged."""
    verified = bool((json_body()).get('verified'))
    with db() as con:
        row = con.execute(
            "UPDATE users SET is_verified=%s, verified_at = CASE WHEN %s THEN NOW() ELSE NULL END "
            "WHERE id=%s AND role='trader' RETURNING id, store_name, username, is_verified",
            (verified, verified, trader_id)).fetchone()
        if not row:
            return jsonify(error='Trader not found.'), 404
        con.execute(
            """INSERT INTO admin_audit_log(admin_user_id, action, target_type, target_id, details)
               VALUES (%s, %s, 'trader', %s, jsonb_build_object('username', %s::text))""",
            (g.user['id'], 'trader_verified' if verified else 'trader_unverified', trader_id, row['username']))
        escrow_service.notify(
            con, trader_id,
            'Your shop is now verified' if verified else 'Verified badge removed',
            'Shoppers now see the Verified badge on your shop.' if verified
            else 'The Verified badge was removed from your shop. Contact support if you think this is a mistake.',
            'trader-dashboard')
    name = row['store_name'] or row['username']
    return jsonify(message=f"{name} is now verified." if verified else f"{name} is no longer verified.",
                   is_verified=row['is_verified'])
