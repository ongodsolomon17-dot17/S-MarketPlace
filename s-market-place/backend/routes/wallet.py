"""A trader's money: bank details, earnings, payout requests, and notifications for everyone."""
import time

from flask import Blueprint, current_app, g, jsonify, request

import config
import escrow_service
import payment_providers
import payment_service
import payout_rules
import payout_transfer_service
from decimal import ROUND_CEILING, Decimal, InvalidOperation

from auth import require_login, require_role
from database import db
from helpers import (TOO_MANY_MESSAGE, iso, json_body, too_many_requests)
from routes.trader_tools import check_pin
from routes import phone_verify

bp = Blueprint('wallet', __name__)

_bank_cache = {}      # (provider, country) -> (loaded_at, banks); a bank list barely changes, so keep it for a day


def get_banks(provider, bank_country):
    """A country's banks from its payment provider (cached for 24 hours)."""
    hit = _bank_cache.get((provider, bank_country))
    if not hit or time.time() - hit[0] > 86400:
        hit = (time.time(), payment_providers.banks(provider, bank_country))
        _bank_cache[(provider, bank_country)] = hit
    return hit[1]


def my_rules(con):
    """This member's country payout rules."""
    return payment_providers.payout_rules(con, g.user.get('country') or 'ng')


NOT_OPEN = 'Payouts are not open in your country yet. You can keep selling; we will tell you when payouts open.'


@bp.get('/api/banks')
@require_login
def list_banks():
    with db() as con:
        rules = my_rules(con)
    if not rules or not rules['open']:
        return jsonify(error=NOT_OPEN), 503
    try:
        return jsonify(banks=get_banks(rules['provider'], rules['bank_country']), digits_min=rules['min'], digits_max=rules['max'], verifies_name=rules['resolve'])
    except Exception:    # noqa: BLE001
        current_app.logger.exception('Could not load banks')
        return jsonify(error='We could not load the list of banks. Please try again.'), 502


# ----------------------------------------------------------------------------- where a trader gets paid
@bp.get('/api/trader/payout-account')
@require_role('trader')
def get_payout_account():
    with db() as con:
        account = con.execute('SELECT bank_code, bank_name, account_number, account_name, changed_at, name_verified FROM payout_accounts WHERE trader_id=%s',
                              (g.user['id'],)).fetchone()
        rules = my_rules(con)
    return jsonify(account=dict(account) if account else None, hold_hours=PAYOUT_HOLD_HOURS, payouts_open=bool(rules and rules['open']),
                   digits_min=rules['min'] if rules else 10, digits_max=rules['max'] if rules else 10, verifies_name=bool(rules and rules['resolve']))


@bp.post('/api/trader/payout-account/verify')
@require_role('trader')
def verify_payout_account():
    """Look the account up and show it back BEFORE anything is saved. Nothing is stored here."""
    if too_many_requests('bank-verify', 20, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    data = json_body()
    with db() as con:
        rules = my_rules(con)
    if not rules or not rules['open']:
        return jsonify(error=NOT_OPEN), 503
    bank_code, number = str(data.get('bank_code', '')).strip(), str(data.get('account_number', '')).strip()
    if not (number.isdigit() and rules['min'] <= len(number) <= rules['max']):
        wanted = str(rules['min']) if rules['min'] == rules['max'] else f"{rules['min']} to {rules['max']}"
        return jsonify(error=f'An account number in your country has {wanted} digits.'), 400
    try:
        bank = next((b for b in get_banks(rules['provider'], rules['bank_country']) if b['code'] == bank_code), None)
        if not bank:
            return jsonify(error='Choose your bank from the list.'), 400
        if not rules['resolve']:                          # this country cannot look names up: the trader confirms what they typed
            name = ' '.join(str(data.get('account_name', '')).split())[:120]
            if len(name) < 3:
                return jsonify(error='Type the account name exactly as your bank shows it.'), 400
            return jsonify(bank_name=bank['name'], account_number=number, account_name=name, name_verified=False, name_match=None)
        name = payment_providers.resolve_account(rules['provider'], number, bank_code)
    except Exception:    # noqa: BLE001
        current_app.logger.exception('Bank verify failed')
        return jsonify(error='We could not check that account right now. Please try again.'), 502
    if not name:
        return jsonify(error='We could not find that account. Check the bank and the account number.'), 400
    mine = {w for w in f"{g.user.get('first_name') or ''} {g.user.get('last_name') or ''}".lower().split() if len(w) > 1}
    theirs = set(name.lower().replace(',', ' ').split())
    return jsonify(bank_name=bank['name'], account_number=number, account_name=name, name_verified=True,
                   name_match=(bool(mine & theirs) if mine else None))


@bp.post('/api/trader/payout-account')
@require_role('trader')
def save_payout_account():
    """Save the bank account. Paystack looks up the account holder's name, which is stored and shown back."""
    if too_many_requests('bank-account', 10, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    data = json_body()
    with db() as con:                                   # a trader with a PIN must enter it before the bank details change
        rules = my_rules(con)
        if not rules or not rules['open']:
            return jsonify(error=NOT_OPEN), 503
        err = check_pin(con, g.user['id'], data.get('pin'), required=True)
        if err:
            return err
    bank_code, number = str(data.get('bank_code', '')).strip(), str(data.get('account_number', '')).strip()
    if not (number.isdigit() and rules['min'] <= len(number) <= rules['max']):
        wanted = str(rules['min']) if rules['min'] == rules['max'] else f"{rules['min']} to {rules['max']}"
        return jsonify(error=f'An account number in your country has {wanted} digits.'), 400
    verified = True
    try:
        bank = next((b for b in get_banks(rules['provider'], rules['bank_country']) if b['code'] == bank_code), None)
        if not bank:
            return jsonify(error='Choose your bank from the list.'), 400
        if rules['resolve']:
            account_name = payment_providers.resolve_account(rules['provider'], number, bank_code)
        else:                                            # this country cannot check names: the trader types it and admins are warned
            account_name, verified = ' '.join(str(data.get('account_name', '')).split())[:120], False
            if len(account_name) < 3:
                return jsonify(error='Type the account name exactly as your bank shows it.'), 400
    except Exception:    # noqa: BLE001
        current_app.logger.exception('Bank lookup failed')
        return jsonify(error='We could not check that account right now. Please try again.'), 502
    if not account_name:
        return jsonify(error='We could not find that account. Check the bank and the account number.'), 400
    with db() as con:
        before = con.execute('SELECT bank_code, account_number FROM payout_accounts WHERE trader_id=%s', (g.user['id'],)).fetchone()
        changed = bool(before) and (before['bank_code'], before['account_number']) != (bank_code, number)
        con.execute(
            """INSERT INTO payout_accounts(trader_id, bank_code, bank_name, account_number, account_name, name_verified)
               VALUES(%s,%s,%s,%s,%s,%s)
               ON CONFLICT (trader_id) DO UPDATE SET bank_code=EXCLUDED.bank_code, bank_name=EXCLUDED.bank_name,
                   account_number=EXCLUDED.account_number, account_name=EXCLUDED.account_name, name_verified=EXCLUDED.name_verified, verified_at=NOW(),
                   changed_at=CASE WHEN %s THEN NOW() ELSE payout_accounts.changed_at END""",
            (g.user['id'], bank_code, bank['name'], number, account_name, verified, changed))
        if changed:                       # swapping the account is what a thief does first, so the owner is told and payouts pause for a day
            escrow_service.notify(con, g.user['id'], 'Your payout bank account was changed',
                                  f'Payouts are paused for {PAYOUT_HOLD_HOURS} hours for your safety. If this was not you, change your password and use "Log out of all devices".', 'settings')
    if changed:
        return jsonify(message=f'Saved: {account_name}, {bank["name"]}. For your safety, payouts are paused for {PAYOUT_HOLD_HOURS} hours after a bank change.',
                       hold_hours=PAYOUT_HOLD_HOURS,
                       account=dict(bank_code=bank_code, bank_name=bank['name'], account_number=number, account_name=account_name, name_verified=verified))
    return jsonify(message=f'Saved: {account_name}, {bank["name"]}.',
                   account=dict(bank_code=bank_code, bank_name=bank['name'], account_number=number, account_name=account_name, name_verified=verified))


# ----------------------------------------------------------------------------- earnings and payouts
@bp.get('/api/trader/earnings')
@require_role('trader')
def earnings():
    """The trader's money at a glance: in escrow, on hold in a dispute, available, and payout history."""
    with db() as con:
        balances = escrow_service.trader_balances(con, g.user['id'])
        has_account = con.execute('SELECT 1 FROM payout_accounts WHERE trader_id=%s', (g.user['id'],)).fetchone() is not None
        rules = my_rules(con)
        min_payout = _min_payout(rules)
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
        min_payout=float(min_payout), commission_percent=float(config.COMMISSION_PERCENT), has_account=has_account,
        currency=rules['currency'] if rules else 'NGN', payouts_open=bool(rules and rules['open']),
        can_request=bool(rules and rules['open']) and has_account and balances['available'] >= min_payout and balances['requested'] == 0,
        weekly_sales=[{**dict(day), 'amount': float(day['amount']), 'orders': int(day['orders'])} for day in weekly_sales],
        payouts=[{**dict(row), 'amount': float(row['amount']), 'created_at': iso(row['created_at']), 'resolved_at': iso(row['resolved_at'])}
                 for row in history])


def _min_payout(rules):
    """The country's own smallest payout, else the platform default (naira)."""
    if rules and rules['min_payout'] is not None:
        return Decimal(rules['min_payout'])
    return config.MIN_PAYOUT if not rules or rules['currency'] == 'NGN' else Decimal('1')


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
        blocked = phone_verify.gate(g.user)
        if blocked:
            return blocked
        err = check_pin(con, g.user['id'], data.get('pin'), required=True)
        if err:
            return err
        rules = my_rules(con)
        if not rules or not rules['open']:
            return jsonify(error=NOT_OPEN), 503
        sym, min_payout = rules['symbol'], _min_payout(rules)
        account = con.execute('SELECT bank_code, bank_name, account_number, account_name, changed_at, name_verified FROM payout_accounts WHERE trader_id=%s',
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
        if available < min_payout:
            return jsonify(error=f'The minimum payout is {escrow_service.money(min_payout, sym)}.'), 400
        if data.get('amount') in (None, ''):
            amount = available
        else:
            try:
                amount = Decimal(str(data['amount'])).quantize(Decimal('0.01'))
            except (InvalidOperation, ValueError):
                return jsonify(error='Enter a valid payout amount.'), 400
        smallest = min(available, max((available * PAYOUT_MIN_SHARE).quantize(Decimal('0.01'), rounding=ROUND_CEILING), min_payout))
        if amount > available:
            return jsonify(error='You cannot request more than your available balance.'), 400
        if amount < smallest:
            return jsonify(error=f'The smallest payout is {escrow_service.money(smallest, sym)} (40% of your available balance).'), 400
        country_row = con.execute('SELECT currency, payout_limit_per_unverified, payout_limit_per_verified, payout_limit_daily_unverified, payout_limit_daily_verified '
                                  'FROM country_settings WHERE country=%s', (g.user['country'],)).fetchone()
        decision, reasons = payout_rules.evaluate(con, g.user, account, amount, country_row)
        payout = con.execute(
            'INSERT INTO payouts(trader_id, amount, bank_code, bank_name, account_number, account_name, name_verified, auto_decision, review_reasons) '
            'VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id',
            (g.user['id'], amount, account['bank_code'], account['bank_name'], account['account_number'], account['account_name'], account['name_verified'], decision, reasons)).fetchone()
        payout_rules.log_event(con, payout['id'], 'requested', f"{amount} · decision={decision}" + (f" · {','.join(reasons)}" if reasons else ''))
        escrow_service.notify_admins(con, 'Payout requested',
                                     f"{g.user['store_name'] or g.user['username']} asked for {escrow_service.money(amount, sym)}.", 'admin')
    outcome = 'skipped'
    if decision == 'auto':                       # the request is saved; now (outside that transaction) try to send it
        try:
            outcome = payout_transfer_service.send_now(payout['id'])
        except Exception:    # noqa: BLE001        (never fail the request: the payout is safely recorded and the sweep or an admin will handle it)
            current_app.logger.exception('Automatic payout send failed')
    if outcome in ('sent', 'pending'):
        text = f"Payout of {escrow_service.money(amount, sym)} is on its way to {account['account_name']}. You will be told when it arrives."
    else:
        text = f"Payout of {escrow_service.money(amount, sym)} requested. It will be sent to {account['account_name']}."
    return jsonify(message=text, payout_id=payout['id'], sending=outcome in ('sent', 'pending'))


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
