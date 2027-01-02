"""Decides whether a payout request could be paid automatically, and records why not when it could not.

Nothing here moves money. The answer is either 'auto' (every check passed) or 'manual' (an admin must look at it) plus the reasons.
Anything unknown counts against the payout: a missing limit, a missing account check or a failed lookup means 'manual'.
"""
import re
from decimal import Decimal

import config

# reason code -> words an admin (and the trader, in the app) can read
REASONS = {
    'limits_not_set': "This country's automatic payout limits have not been set.",
    'over_payout_limit': 'The amount is above the per-payout limit.',
    'over_daily_limit': "The trader's payouts in the last 24 hours would go above the daily limit.",
    'account_not_checked': "The bank did not confirm the account name.",
    'name_mismatch': "The bank account name does not look like the trader's name.",
    'account_changed_recently': 'The bank account was changed in the last 3 days.',
    'weak_security': 'The trader has neither two-step login nor a verified phone number.',
    'open_dispute': 'The trader has an open buyer dispute.',
    'active_strike': 'The trader has an active strike.',
    'appeal_pending': 'The trader has an appeal waiting for a decision.',
    'transfer_failed': 'The automatic bank transfer failed. Nothing was taken from the balance.',
    'transfer_reversed': 'The bank sent the transfer back.',
    'transfer_not_found': 'The transfer could not be found at the provider.',
    'transfer_refused': 'The provider refused the automatic transfer.',
    'provider_balance_low': 'The provider balance is too low to send this payout.',
    'provider_needs_otp': 'The provider wants a confirmation code for transfers. Turn the transfer OTP off in its dashboard.',
    'new_trader': 'A new trader who is not verified yet (account age or completed sales too low).',
}


def limits_for(row):
    """The four limits for a country: its own where an admin saved them, else the code default (naira countries only). None = not set."""
    d = config.PAYOUT_LIMIT_DEFAULTS if not row or row['currency'] == 'NGN' else {}
    pick = lambda col, key: row[col] if row and row[col] is not None else d.get(key)   # noqa: E731
    return {'per_unverified': pick('payout_limit_per_unverified', 'per_payout_unverified'),
            'per_verified': pick('payout_limit_per_verified', 'per_payout_verified'),
            'daily_unverified': pick('payout_limit_daily_unverified', 'daily_unverified'),
            'daily_verified': pick('payout_limit_daily_verified', 'daily_verified')}


def _words(text):
    return {w for w in re.sub(r'[^a-z ]', ' ', str(text or '').lower()).split() if len(w) > 1}


def evaluate(con, user, account, amount, country_row):
    """Return ('auto' | 'manual', [reason codes]) for a payout of `amount` by `user` to `account`. Call inside the request's transaction."""
    reasons = []
    uid, amount = user['id'], Decimal(amount)
    verified = bool(user.get('is_verified'))
    lim = limits_for(country_row)
    per, daily = lim['per_verified' if verified else 'per_unverified'], lim['daily_verified' if verified else 'daily_unverified']
    if per is None or daily is None:
        reasons.append('limits_not_set')
    else:
        if amount > per:
            reasons.append('over_payout_limit')
        today = con.execute("SELECT COALESCE(SUM(amount), 0) AS s FROM payouts WHERE trader_id=%s AND status IN ('requested','processing','paid') "
                            "AND created_at > NOW() - INTERVAL '24 hours'", (uid,)).fetchone()['s']
        if Decimal(today) + amount > daily:
            reasons.append('over_daily_limit')
    if not account or not account['name_verified']:
        reasons.append('account_not_checked')
    elif not (_words(f"{user.get('first_name', '')} {user.get('last_name', '')}") & _words(account['account_name'])):
        reasons.append('name_mismatch')
    if account and account['changed_at']:
        recent = con.execute("SELECT %s > NOW() - make_interval(hours => %s) AS r", (account['changed_at'], config.AUTO_PAYOUT_MIN_ACCOUNT_AGE_HOURS)).fetchone()['r']
        if recent:
            reasons.append('account_changed_recently')
    has_2fa = con.execute('SELECT 1 FROM user_mfa WHERE user_id=%s AND enabled_at IS NOT NULL', (uid,)).fetchone()
    if not has_2fa and not user.get('phone_verified_at'):
        reasons.append('weak_security')
    if con.execute("SELECT 1 FROM disputes d JOIN order_items oi ON oi.id=d.order_item_id WHERE oi.trader_id=%s AND d.status='open' LIMIT 1", (uid,)).fetchone():
        reasons.append('open_dispute')
    if con.execute("SELECT 1 FROM mod_actions WHERE trader_id=%s AND strike AND status='active' LIMIT 1", (uid,)).fetchone():
        reasons.append('active_strike')
    if con.execute("SELECT 1 FROM mod_appeals WHERE trader_id=%s AND outcome IS NULL LIMIT 1", (uid,)).fetchone():
        reasons.append('appeal_pending')
    if not verified:
        sales = con.execute("SELECT COUNT(DISTINCT order_id) AS n FROM order_items WHERE trader_id=%s AND escrow_status='released'", (uid,)).fetchone()['n']
        age_ok = con.execute("SELECT created_at <= NOW() - make_interval(days => %s) AS ok FROM users WHERE id=%s",
                             (config.AUTO_PAYOUT_NEW_TRADER_DAYS, uid)).fetchone()['ok']
        if not age_ok or sales < config.AUTO_PAYOUT_NEW_TRADER_ORDERS:
            reasons.append('new_trader')
    return ('manual' if reasons else 'auto'), reasons


def log_event(con, payout_id, event, detail=''):
    """One line in the append-only trail (the database refuses edits and deletes)."""
    con.execute('INSERT INTO payout_events(payout_id, event, detail) VALUES(%s,%s,%s)', (payout_id, event, str(detail)[:500]))


def reconcile(con):
    """Money check: for every trader, released sales minus paid and waiting payouts must never be below zero,
    and a payout may not be marked paid without a reference. Returns a list of problems (empty = all good)."""
    problems = []
    for r in con.execute(
        """SELECT u.id, u.username,
                  COALESCE((SELECT SUM(seller_amount) FROM order_items WHERE trader_id=u.id AND escrow_status='released'), 0) AS released,
                  COALESCE((SELECT SUM(amount) FROM payouts WHERE trader_id=u.id AND status IN ('paid','requested','processing')), 0) AS taken
           FROM users u WHERE u.role='trader' AND EXISTS (SELECT 1 FROM payouts p WHERE p.trader_id=u.id)""").fetchall():
        if Decimal(r['taken']) > Decimal(r['released']):
            problems.append({'kind': 'overdrawn', 'trader_id': r['id'], 'username': r['username'],
                             'released': float(r['released']), 'paid_or_requested': float(r['taken'])})
    for r in con.execute("SELECT id FROM payouts WHERE status='paid' AND reference=''").fetchall():
        problems.append({'kind': 'paid_without_reference', 'payout_id': r['id']})
    return problems
