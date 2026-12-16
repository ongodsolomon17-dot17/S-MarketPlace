"""A trader's money: bank details, earnings, payout requests, and notifications for everyone."""
import time

from flask import Blueprint, current_app, g, jsonify, request

import config
import escrow_service
import payment_service
from decimal import ROUND_CEILING, Decimal, InvalidOperation

from auth import require_login, require_role
from database import db
from helpers import (TOO_MANY_MESSAGE, iso, json_body, too_many_requests)
from routes.trader_tools import check_pin

bp = Blueprint('wallet', __name__)

_bank_cache = {'loaded_at': 0.0, 'banks': []}      # the bank list barely changes, so keep it for a day


def get_banks():
    """Nigerian banks from Paystack (cached for 24 hours)."""
    if not _bank_cache['banks'] or time.time() - _bank_cache['loaded_at'] > 86400:
        _bank_cache['banks'] = payment_service.paystack_banks()
        _bank_cache['loaded_at'] = time.time()
    return _bank_cache['banks']


@bp.get('/api/banks')
@require_login
def list_banks():
    if not config.PAYSTACK_SECRET_KEY:
        return jsonify(error='Bank details cannot be added yet because payments are not set up.'), 503
    try:
        return jsonify(banks=get_banks())
    except Exception:    # noqa: BLE001
        current_app.logger.exception('Could not load banks')
        return jsonify(error='We could not load the list of banks. Please try again.'), 502


# ----------------------------------------------------------------------------- where a trader gets paid
@bp.get('/api/trader/payout-account')
@require_role('trader')
def get_payout_account():
    with db() as con:
        account = con.execute('SELECT bank_code, bank_name, account_number, account_name, changed_at FROM payout_accounts WHERE trader_id=%s',
                              (g.user['id'],)).fetchone()
    return jsonify(account=dict(account) if account else None, hold_hours=PAYOUT_HOLD_HOURS)


@bp.post('/api/trader/payout-account')
@require_role('trader')
def save_payout_account():
    """Save the bank account. Paystack looks up the account holder's name, which is stored and shown back."""
    if too_many_requests('bank-account', 10, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    if not config.PAYSTACK_SECRET_KEY:
        return jsonify(error='Bank details cannot be added yet because payments are not set up.'), 503
    data = json_body()
    with db() as con:                                   # a trader with a PIN must enter it before the bank details change
        err = check_pin(con, g.user['id'], data.get('pin'), required=True)
        if err:
            return err
    bank_code, number = str(data.get('bank_code', '')).strip(), str(data.get('account_number', '')).strip()
    if not (number.isdigit() and len(number) == 10):
        return jsonify(error='A Nigerian account number has exactly 10 digits.'), 400
    try:
        bank = next((b for b in get_banks() if b['code'] == bank_code), None)
        if not bank:
            return jsonify(error='Choose your bank from the list.'), 400
        account_name = payment_service.paystack_resolve_account(number, bank_code)
    except Exception:    # noqa: BLE001
        current_app.logger.exception('Bank lookup failed')
        return jsonify(error='We could not check that account right now. Please try again.'), 502
    if not account_name:
        return jsonify(error='We could not find that account. Check the bank and the account number.'), 400
    with db() as con:
        before = con.execute('SELECT bank_code, account_number FROM payout_accounts WHERE trader_id=%s', (g.user['id'],)).fetchone()
        changed = bool(before) and (before['bank_code'], before['account_number']) != (bank_code, number)
        con.execute(
            """INSERT INTO payout_accounts(trader_id, bank_code, bank_name, account_number, account_name)
               VALUES(%s,%s,%s,%s,%s)
               ON CONFLICT (trader_id) DO UPDATE SET bank_code=EXCLUDED.bank_code, bank_name=EXCLUDED.bank_name,
                   account_number=EXCLUDED.account_number, account_name=EXCLUDED.account_name, verified_at=NOW(),
                   changed_at=CASE WHEN %s THEN NOW() ELSE payout_accounts.changed_at END""",
            (g.user['id'], bank_code, bank['name'], number, account_name, changed))
        if changed:                       # swapping the account is what a thief does first, so the owner is told and payouts pause for a day
            escrow_service.notify(con, g.user['id'], 'Your payout bank account was changed',
                                  f'Payouts are paused for {PAYOUT_HOLD_HOURS} hours for your safety. If this was not you, change your password and use "Log out of all devices".', 'settings')
    if changed:
        return jsonify(message=f'Saved: {account_name}, {bank["name"]}. For your safety, payouts are paused for {PAYOUT_HOLD_HOURS} hours after a bank change.',
                       hold_hours=PAYOUT_HOLD_HOURS,
                       account=dict(bank_code=bank_code, bank_name=bank['name'], account_number=number, account_name=account_name))
    return jsonify(message=f'Saved: {account_name}, {bank["name"]}.',
                   account=dict(bank_code=bank_code, bank_name=bank['name'], account_number=number, account_name=account_name))


# ----------------------------------------------------------------------------- earnings and payouts
@bp.get('/api/trader/earnings')
@require_role('trader')
def earnings():
    """The trader's money at a glance: in escrow, on hold in a dispute, available, and payout history."""
    with db() as con:
        balances = escrow_service.trader_balances(con, g.user['id'])
        has_account = con.execute('SELECT 1 FROM payout_accounts WHERE trader_id=%s', (g.user['id'],)).fetchone() is not None
        history = con.execute('SELECT id, amount, status, reference, note, created_at, resolved_at FROM payouts '
                              'WHERE trader_id=%s ORDER BY id DESC LIMIT 10', (g.user['id'],)).fetchall()
        weekly_sales = con.execute(
            """SELECT to_char(days.day, 'YYYY-MM-DD') AS date,
                      to_char(days.day, 'Dy') AS label,
                      COALESCE(SUM(oi.seller_amount), 0) AS amount,
                      COUNT(DISTINCT oi.order_id)::INTEGER AS orders
               FROM generate_series(
                    ((NOW() AT TIME ZONE 'Africa/Lagos')::date - 6)::timestamp,
                    (NOW() AT TIME ZONE 'Africa/Lagos')::date::timestamp,
                    INTERVAL '1 day'
               ) AS days(day)
               LEFT JOIN orders o
                 ON timezone('Africa/Lagos', COALESCE(o.paid_at, o.created_at)) >= days.day
                AND timezone('Africa/Lagos', COALESCE(o.paid_at, o.created_at)) < days.day + INTERVAL '1 day'
                AND o.status = 'Paid'
               LEFT JOIN order_items oi
                 ON oi.order_id = o.id
                AND oi.trader_id = %s
                AND oi.escrow_status <> 'refunded'
               GROUP BY days.day
               ORDER BY days.day""",
            (g.user['id'],)
        ).fetchall()
    return jsonify(
        in_escrow=float(balances['in_escrow']), disputed=float(balances['disputed']), available=float(balances['available']),
        requested=float(balances['requested']), paid_out=float(balances['paid_out']),
        min_payout=float(config.MIN_PAYOUT), commission_percent=float(config.COMMISSION_PERCENT), has_account=has_account,
        can_request=has_account and balances['available'] >= config.MIN_PAYOUT and balances['requested'] == 0,
        weekly_sales=[{**dict(day), 'amount': float(day['amount']), 'orders': int(day['orders'])} for day in weekly_sales],
        payouts=[{**dict(row), 'amount': float(row['amount']), 'created_at': iso(row['created_at']), 'resolved_at': iso(row['resolved_at'])}
                 for row in history])


PAYOUT_HOLD_HOURS = 24                  # payouts pause for this long after the bank account is swapped for a different one
PAYOUT_MIN_SHARE = Decimal('0.40')      # a payout must be at least 40% of the available balance


@bp.post('/api/trader/payouts')
@require_role('trader')
def request_payout():
    """Ask for part of the available balance (at least 40% of it) to be paid to the saved bank account.

    The body may hold {"amount": 7500.00, "pin": "1234"}. Without an amount the whole available balance is requested.
    """
    data = json_body()
    if g.user.get('suspended_at'):
        return jsonify(error='Payouts are paused while your account is suspended. Open Account → Moderation to see why and to appeal.'), 403
    with db() as con:
        con.execute('SELECT id FROM users WHERE id=%s FOR UPDATE', (g.user['id'],))       # one request at a time per trader
        err = check_pin(con, g.user['id'], data.get('pin'), required=True)
        if err:
            return err
        account = con.execute('SELECT bank_name, account_number, account_name, changed_at FROM payout_accounts WHERE trader_id=%s',
                              (g.user['id'],)).fetchone()
        if not account:
            return jsonify(error='Add your bank details first (Settings → Payout account).'), 400
        if account['changed_at']:
            left = con.execute("SELECT EXTRACT(EPOCH FROM (%s + make_interval(hours => %s) - NOW())) AS s", (account['changed_at'], PAYOUT_HOLD_HOURS)).fetchone()['s']
            if left and left > 0:
                hours = int(left // 3600) + 1
                return jsonify(error=f'For your safety, payouts are paused after a bank account change. You can request a payout in about {hours} hour{"" if hours == 1 else "s"}.',
                               hold_hours_left=hours), 403
        balances = escrow_service.trader_balances(con, g.user['id'])
        if balances['requested'] > 0:
            return jsonify(error='You already have a payout waiting to be paid.'), 409
        available = balances['available']
        if available < config.MIN_PAYOUT:
            return jsonify(error=f'The minimum payout is {escrow_service.naira(config.MIN_PAYOUT)}.'), 400
        if data.get('amount') in (None, ''):
            amount = available
        else:
            try:
                amount = Decimal(str(data['amount'])).quantize(Decimal('0.01'))
            except (InvalidOperation, ValueError):
                return jsonify(error='Enter a valid payout amount.'), 400
        smallest = min(available, max((available * PAYOUT_MIN_SHARE).quantize(Decimal('0.01'), rounding=ROUND_CEILING), config.MIN_PAYOUT))
        if amount > available:
            return jsonify(error='You cannot request more than your available balance.'), 400
        if amount < smallest:
            return jsonify(error=f'The smallest payout is {escrow_service.naira(smallest)} (40% of your available balance).'), 400
        payout = con.execute(
            'INSERT INTO payouts(trader_id, amount, bank_name, account_number, account_name) VALUES(%s,%s,%s,%s,%s) RETURNING id',
            (g.user['id'], amount, account['bank_name'], account['account_number'], account['account_name'])).fetchone()
        escrow_service.notify_admins(con, 'Payout requested',
                                     f"{g.user['store_name'] or g.user['username']} asked for {escrow_service.naira(amount)}.", 'admin')
    return jsonify(message=f"Payout of {escrow_service.naira(amount)} requested. It will be sent to {account['account_name']}.",
                   payout_id=payout['id'])


# ----------------------------------------------------------------------------- notifications (everyone)
@bp.get('/api/notifications')
@require_login
def list_notifications():
    with db() as con:
        rows = con.execute('SELECT id, title, body, link, read_at IS NOT NULL AS is_read, created_at FROM notifications '
                           'WHERE user_id=%s ORDER BY id DESC LIMIT 30', (g.user['id'],)).fetchall()
        unread = con.execute('SELECT COUNT(*) AS n FROM notifications WHERE user_id=%s AND read_at IS NULL', (g.user['id'],)).fetchone()['n']
    return jsonify(unread=unread, notifications=[{**dict(row), 'created_at': iso(row['created_at'])} for row in rows])


@bp.post('/api/notifications/read')
@require_login
def mark_notifications_read():
    with db() as con:
        con.execute('UPDATE notifications SET read_at = NOW() WHERE user_id=%s AND read_at IS NULL', (g.user['id'],))
    return jsonify(ok=True)
