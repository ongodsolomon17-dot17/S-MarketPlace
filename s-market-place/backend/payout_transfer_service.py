"""Sends approved payouts to the trader's bank through the payment provider, and follows each one until the bank has the money.

Safety rules this file keeps:
  * Nothing is sent unless AUTO_PAYOUT_ENABLED=1 on Render AND the country's own switch is on AND the decision engine said 'auto'.
  * A payout is claimed in the database (status 'processing', unique provider reference) and committed BEFORE the provider is called,
    so two workers can never send the same payout and a crash can never send it twice.
  * If we cannot tell whether the provider made the transfer, we ask it by reference. We never send again on our own.
  * A failed, reversed or lost transfer goes back to 'requested' as manual review. An admin decides what happens next.
  * Every step is written to payout_events.
"""
import logging

import config
import countries
import escrow_service
import payment_providers
import payment_service
import payout_rules
from database import db

log = logging.getLogger(__name__)
FRESH_MINUTES = 30            # an 'auto' decision older than this is not acted on any more: an admin looks at it
LOST_AFTER_MINUTES = 15       # a processing payout the provider has never heard of after this long is handed to an admin
CHECK_AFTER_MINUTES = 2       # start asking the provider about a processing payout after this long


def _gate(con, trader_id):
    """The country row when automatic sending is allowed for this trader right now, else None."""
    row = con.execute('SELECT cs.auto_payout, cs.currency, cs.payment_provider FROM users u JOIN country_settings cs ON cs.country = u.country WHERE u.id=%s', (trader_id,)).fetchone()
    if not config.AUTO_PAYOUT_ENABLED or not row or not row['auto_payout']:
        return None
    return row if payment_providers.transfer_supported(row['payment_provider'], row['currency']) else None


def _currency(con, trader_id):
    row = con.execute("SELECT COALESCE(cs.currency,'NGN') AS c, COALESCE(cs.currency_symbol,'₦') AS s FROM users u LEFT JOIN country_settings cs ON cs.country=u.country WHERE u.id=%s", (trader_id,)).fetchone()
    return row['c'], row['s']


def _to_manual(con, payout_id, code, detail=''):
    """Hand a payout that did not go through to the admins. The trader's balance is untouched: it still counts as requested."""
    row = con.execute("UPDATE payouts SET status='requested', auto_decision='manual', resolved_at=NULL, reference='', "
                      "review_reasons = CASE WHEN %s = ANY(review_reasons) THEN review_reasons ELSE array_append(review_reasons, %s) END "
                      "WHERE id=%s AND status IN ('processing','paid') AND provider_reference IS NOT NULL RETURNING trader_id, amount", (code, code, payout_id)).fetchone()
    if not row:
        return False
    payout_rules.log_event(con, payout_id, code, detail)
    cur, sym = _currency(con, row['trader_id'])
    escrow_service.notify(con, row['trader_id'], 'Your payout needs a quick review',
                          f"We could not send {escrow_service.money(row['amount'], sym)} automatically. Our team will look at it. Your balance has not changed.", 'trader-dashboard')
    escrow_service.notify_admins(con, 'Automatic payout needs you', f"Payout #{payout_id}: {payout_rules.REASONS.get(code, code)}", 'admin')
    return True


def _mark_paid(con, payout_id, transfer_code=''):
    row = con.execute("UPDATE payouts SET status='paid', resolved_at=NOW(), reference=COALESCE(NULLIF(%s,''), provider_reference), "
                      "transfer_code=CASE WHEN %s<>'' THEN %s ELSE transfer_code END "
                      "WHERE id=%s AND status='processing' RETURNING trader_id, amount, account_name", (transfer_code, transfer_code, transfer_code, payout_id)).fetchone()
    if not row:
        return False
    payout_rules.log_event(con, payout_id, 'paid', 'automatic transfer confirmed by the provider')
    cur, sym = _currency(con, row['trader_id'])
    escrow_service.notify(con, row['trader_id'], 'Payout sent', f"{escrow_service.money(row['amount'], sym)} was sent to {row['account_name']}.", 'trader-dashboard')
    return True


def send_now(payout_id):
    """Try to send one payout. Returns 'sent', 'pending' (provider has it, waiting), 'manual' (handed to admins) or 'skipped'."""
    with db() as con:
        p = con.execute("SELECT p.*, (p.created_at > NOW() - make_interval(mins => %s)) AS fresh FROM payouts p WHERE p.id=%s", (FRESH_MINUTES, payout_id)).fetchone()
        if not p or p['status'] != 'requested' or p['auto_decision'] != 'auto' or not p['fresh'] or not p['bank_code'] or p['provider_reference']:
            return 'skipped'
        gate = _gate(con, p['trader_id'])
        if not gate:
            return 'skipped'
        attempt = int(p['attempts']) + 1
        reference = f'stech-po-{int(payout_id):08d}-{attempt}'
        claimed = con.execute("UPDATE payouts SET status='processing', provider=%s, provider_reference=%s, attempts=%s, sent_at=NOW() "
                              "WHERE id=%s AND status='requested' AND auto_decision='auto' AND provider_reference IS NULL RETURNING id",
                              (gate['payment_provider'], reference, attempt, payout_id)).fetchone()
        if not claimed:
            return 'skipped'
        payout_rules.log_event(con, payout_id, 'sending', f'{gate["payment_provider"]} · {reference}')
        currency, amount, args = gate['currency'], p['amount'], dict(name=p['account_name'], number=p['account_number'], bank_code=p['bank_code'])
        provider = gate['payment_provider']
    # the claim is committed; only now is the provider called
    try:
        result = payment_providers.create_transfer(provider, currency=currency, amount_minor=countries.to_minor(amount, currency), reference=reference,
                                                   reason=f'STECH MART payout #{payout_id}', **args)
    except payment_service.TransferUnknown as exc:
        with db() as con:
            payout_rules.log_event(con, payout_id, 'unknown_outcome', str(exc))
        return 'pending'
    except payment_service.TransferRefused as exc:
        code = 'provider_balance_low' if 'balance' in str(exc).lower() else 'transfer_refused'
        with db() as con:
            _to_manual(con, payout_id, code, str(exc))
        return 'manual'
    except Exception:    # noqa: BLE001   (a bug on our side: we do not know what happened, so ask the provider later instead of sending again)
        log.exception('Payout transfer call failed')
        with db() as con:
            payout_rules.log_event(con, payout_id, 'unknown_outcome', 'internal error while calling the provider')
        return 'pending'
    return _apply(payout_id, result.get('status', ''), result.get('transfer_code', ''))


def _apply(payout_id, status, transfer_code=''):
    """Act on the provider's word about a transfer. Returns 'sent', 'pending' or 'manual'."""
    with db() as con:
        if transfer_code:
            con.execute("UPDATE payouts SET transfer_code=%s WHERE id=%s AND transfer_code=''", (transfer_code, payout_id))
        payout_rules.log_event(con, payout_id, 'provider_status', status or 'unknown')
        if status == 'success':
            return 'sent' if _mark_paid(con, payout_id, transfer_code) else 'pending'
        if status == 'otp':
            _to_manual(con, payout_id, 'provider_needs_otp', 'The provider asked for a confirmation code.')
            return 'manual'
        if status in ('failed', 'reversed'):
            _to_manual(con, payout_id, 'transfer_failed' if status == 'failed' else 'transfer_reversed', status)
            return 'manual'
    return 'pending'


def handle_webhook(con_unused, event, data):
    """A signed transfer.success / transfer.failed / transfer.reversed event from the provider. Returns True when it matched a payout of ours."""
    reference = str((data or {}).get('reference', ''))
    with db() as con:
        p = con.execute('SELECT id, trader_id, amount, status FROM payouts WHERE provider_reference=%s', (reference,)).fetchone()
        if not p:
            return False
        currency, _ = _currency(con, p['trader_id'])
        if int(data.get('amount', -1)) != countries.to_minor(p['amount'], currency) or str(data.get('currency', currency)).upper() != currency:
            payout_rules.log_event(con, p['id'], 'webhook_mismatch', f"{event} amount/currency did not match")
            escrow_service.notify_admins(con, 'Payout webhook did not match', f'Payout #{p["id"]}: the provider reported a different amount or currency.', 'admin')
            return True
    status = {'transfer.success': 'success', 'transfer.failed': 'failed', 'transfer.reversed': 'reversed'}.get(event)
    if status:
        _apply(p['id'], status, str(data.get('transfer_code', '')))
    return True


def poll():
    """Follow up every payout the provider is still working on, and send any fresh 'auto' payout that was missed. Runs with the maintenance cycle."""
    if not config.AUTO_PAYOUT_ENABLED:
        return
    with db() as con:
        waiting = con.execute(f"SELECT id, provider, provider_reference, transfer_code, amount, trader_id, (sent_at < NOW() - make_interval(mins => {LOST_AFTER_MINUTES})) AS lost "
                              f"FROM payouts WHERE status='processing' AND sent_at < NOW() - make_interval(mins => {CHECK_AFTER_MINUTES}) ORDER BY id LIMIT 20").fetchall()
        missed = con.execute(f"SELECT id FROM payouts WHERE status='requested' AND auto_decision='auto' AND provider_reference IS NULL "
                             f"AND created_at > NOW() - make_interval(mins => {FRESH_MINUTES}) AND created_at < NOW() - INTERVAL '1 minute' ORDER BY id LIMIT 10").fetchall()
    for p in waiting:
        try:
            got = payment_providers.transfer_status(p['provider'], p['provider_reference'])
        except payment_service.TransferUnknown:
            continue                                  # try again next cycle
        except Exception:    # noqa: BLE001
            log.exception('Payout status check failed')
            continue
        if not got:
            if p['lost']:
                with db() as con:
                    _to_manual(con, p['id'], 'transfer_not_found', 'The provider has no transfer with our reference.')
            continue
        with db() as con:
            currency, _ = _currency(con, p['trader_id'])
        if got['status'] == 'success' and (got['amount_minor'] != countries.to_minor(p['amount'], currency) or got['currency'].upper() != currency):
            with db() as con:
                payout_rules.log_event(con, p['id'], 'status_mismatch', 'the provider reports a different amount or currency')
                escrow_service.notify_admins(con, 'Payout check did not match', f'Payout #{p["id"]}: the provider reports a different amount or currency.', 'admin')
            continue
        _apply(p['id'], got['status'], got.get('transfer_code', ''))
    for p in missed:
        send_now(p['id'])
