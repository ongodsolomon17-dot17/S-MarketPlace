"""Local pricing engine: the platform's own rates (set by the administrator), all in integer kobo.

fee = base minimum + distance charge (tiered bands) + weight surcharge + extra charges, rounded UP to the rounding
step, never below the minimum fee. Beyond the maximum distance or weight the engine refuses to quote."""
from shipping.money import ceil_div, round_up
from shipping.rates import RatesError

NAME = 'local'


class QuoteRefused(Exception):
    """The shipment cannot be priced (too far, too heavy, missing data). The message is safe to show the buyer."""


def distance_charge_kobo(distance_m, bands):
    """Each band prices the kilometres that fall inside it (like income-tax bands). Distance is rounded UP to whole km."""
    km = max(1, ceil_div(distance_m, 1000))
    total, lower = 0, 0
    for band in bands:
        if km <= lower:
            break
        inside = min(km, band['upto_km']) - lower
        if inside > 0:
            total += inside * band['per_km_kobo']
        lower = band['upto_km']
    return total


def weight_surcharge_kobo(chargeable_g, bands):
    kg = chargeable_g / 1000
    for band in bands:
        if kg <= band['upto_kg']:
            return band['surcharge_kobo']
    raise QuoteRefused('This parcel is heavier than we can deliver.')


def price(rates, distance_m, chargeable_g):
    """Returns {'fee_kobo', 'breakdown': [...]} for one shipment."""
    if distance_m > rates['max_distance_km'] * 1000:
        km, limit = ceil_div(distance_m, 1000), int(rates['max_distance_km'])
        raise QuoteRefused(f'This delivery is farther than we currently cover. It is about {km} km from the seller and delivery covers up to {limit} km. '
                           'If that looks wrong, move the pin closer to your real address on the map.')
    if chargeable_g > float(rates['max_weight_kg']) * 1000:
        raise QuoteRefused('This parcel is heavier than we can deliver.')
    distance = distance_charge_kobo(distance_m, rates['distance_bands'])
    weight = weight_surcharge_kobo(chargeable_g, rates['weight_bands'])
    base = rates['min_fee_kobo']
    lines = [{'label': 'Base fee', 'kobo': base}, {'label': 'Distance', 'kobo': distance}, {'label': 'Weight', 'kobo': weight}]
    subtotal = base + distance + weight
    for extra in rates['extra_charges']:
        amount = extra['amount_kobo'] if extra['type'] == 'fixed' else ceil_div(subtotal * extra['percent_bp'], 10000)
        lines.append({'label': extra['name'], 'kobo': amount})
    raw = sum(line['kobo'] for line in lines)
    fee = max(round_up(raw, rates['round_up_to_kobo']), rates['min_fee_kobo'])
    if fee != raw:
        lines.append({'label': 'Rounding', 'kobo': fee - raw})
    return {'fee_kobo': fee, 'breakdown': lines}
