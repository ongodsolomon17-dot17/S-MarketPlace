"""Who pays part of a shipment's delivery fee.

Two separate sources, both worked out from THAT shipment's own fee only (so one trader's sponsorship can never
reduce, or be taken from, another trader's shipment):
  1. the trader's own rule (none / fixed / percent / full), paid by the trader;
  2. at most one admin promo campaign, paid by the platform, applied to what is still left.
Together they can never exceed the fee. Percentages round DOWN so a sponsor never pays more than promised."""
from shipping.money import ceil_div

MODES = ('none', 'fixed', 'percent', 'full')


def _share(kind, fixed_kobo, percent_bp, cap_kobo, base_kobo):
    if base_kobo <= 0 or kind == 'none':
        return 0
    if kind == 'full':
        amount = base_kobo
    elif kind == 'fixed':
        amount = fixed_kobo
    else:
        amount = base_kobo * percent_bp // 10000
    if cap_kobo is not None:
        amount = min(amount, cap_kobo)
    return max(0, min(amount, base_kobo))


def trader_rule(con, trader_id):
    return con.execute('SELECT mode, fixed_kobo, percent_bp, cap_kobo FROM delivery_sponsorships WHERE trader_id=%s', (trader_id,)).fetchone()


def compute(con, trader_id, fee_kobo, items_value_kobo, reserved=None):
    """Returns {'trader_kobo', 'platform_kobo', 'buyer_kobo', 'promo_id', 'promo_name'} for one shipment.
    `reserved` ({promo_id: kobo}) is what earlier shipments in the SAME quote already claimed, so a campaign budget is never promised twice."""
    reserved = reserved if reserved is not None else {}
    rule = trader_rule(con, trader_id)
    trader = _share(rule['mode'], rule['fixed_kobo'], rule['percent_bp'], rule['cap_kobo'], fee_kobo) if rule else 0
    left = fee_kobo - trader
    best, best_amount = None, 0
    if left > 0:
        for promo in con.execute(
                """SELECT id, name, kind, fixed_kobo, percent_bp, cap_kobo, budget_kobo, spent_kobo FROM delivery_promos
                   WHERE is_active AND starts_at <= NOW() AND ends_at > NOW() AND min_items_kobo <= %s
                     AND (trader_id IS NULL OR trader_id = %s) ORDER BY id""", (items_value_kobo, trader_id)).fetchall():
            amount = _share(promo['kind'], promo['fixed_kobo'], promo['percent_bp'], promo['cap_kobo'], left)
            if promo['budget_kobo'] is not None:
                amount = min(amount, promo['budget_kobo'] - promo['spent_kobo'] - reserved.get(promo['id'], 0))
            if amount > best_amount:   # (the largest saving for the buyer wins)
                best, best_amount = promo, amount
    if best:
        reserved[best['id']] = reserved.get(best['id'], 0) + best_amount
    return {'trader_kobo': trader, 'platform_kobo': best_amount, 'buyer_kobo': fee_kobo - trader - best_amount,
            'promo_id': best['id'] if best else None, 'promo_name': best['name'] if best else ''}


def validate_rule(data):
    """Trader input (naira) -> clean values in kobo, or (None, message)."""
    from shipping.money import naira_to_kobo
    mode = str(data.get('mode', ''))
    if mode not in MODES:
        return None, 'Choose none, fixed, percent or full.'
    out = {'mode': mode, 'fixed_kobo': 0, 'percent_bp': 0, 'cap_kobo': None}
    try:
        if mode == 'fixed':
            out['fixed_kobo'] = naira_to_kobo(data.get('fixed'))
            if not 0 < out['fixed_kobo'] <= 10**10:
                return None, 'Enter the amount you will cover, in naira.'
        if mode == 'percent':
            pct = float(data.get('percent'))
            if not 0 < pct <= 100:
                return None, 'Percent must be between 1 and 100.'
            out['percent_bp'] = int(round(pct * 100))
        if data.get('cap') not in (None, ''):
            out['cap_kobo'] = naira_to_kobo(data.get('cap'))
            if not 0 < out['cap_kobo'] <= 10**10:
                return None, 'The most you will cover per delivery must be a positive amount.'
    except (TypeError, ValueError, ArithmeticError):
        return None, 'Enter valid numbers.'
    except Exception:    # noqa: BLE001  (Decimal InvalidOperation)
        return None, 'Enter valid numbers.'
    return out, None
