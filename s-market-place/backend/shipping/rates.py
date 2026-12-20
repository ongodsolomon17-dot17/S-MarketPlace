"""Delivery rates are set by the platform administrator only. Nothing here invents a market price: with no saved
rates the local engine refuses to quote."""
from shipping.money import naira_to_kobo


class RatesError(Exception):
    pass


def load_active_rates(con, country='ng'):
    row = con.execute('SELECT * FROM delivery_rate_config WHERE is_active AND country=%s LIMIT 1', (country or 'ng',)).fetchone()
    if not row:
        raise RatesError('Delivery prices have not been set up yet. Please try again later.')
    return dict(row)


def validate_rate_payload(data):
    """Admin input (naira on the wire) -> clean row values in kobo, or raises RatesError with a plain message."""
    def money(value, label, allow_zero=True):
        try:
            kobo = naira_to_kobo(value)
        except Exception:
            raise RatesError(f'{label} must be a number.')
        if kobo < 0 or (kobo == 0 and not allow_zero) or kobo > 10**11:
            raise RatesError(f'{label} is out of range.')
        return kobo

    def whole(value, label, low, high):
        try:
            n = int(value)
        except (TypeError, ValueError):
            raise RatesError(f'{label} must be a whole number.')
        if not low <= n <= high:
            raise RatesError(f'{label} must be between {low} and {high}.')
        return n

    out = {
        'min_fee_kobo': money(data.get('min_fee'), 'Minimum fee'),
        'volumetric_divisor': whole(data.get('volumetric_divisor'), 'Volumetric divisor', 1000, 20000),
        'max_distance_km': whole(data.get('max_distance_km'), 'Maximum distance (km)', 1, 5000),
        'round_up_to_kobo': money(data.get('round_up_to'), 'Round up to', allow_zero=False),
        'quote_ttl_minutes': whole(data.get('quote_ttl_minutes'), 'Quote lifetime (minutes)', 1, 240),
    }
    try:
        out['max_weight_kg'] = float(data.get('max_weight_kg'))
    except (TypeError, ValueError):
        raise RatesError('Maximum weight must be a number.')
    if not 0 < out['max_weight_kg'] <= 100000:
        raise RatesError('Maximum weight is out of range.')

    bands = data.get('distance_bands')
    if not isinstance(bands, list) or not 1 <= len(bands) <= 12:
        raise RatesError('Add between 1 and 12 distance bands.')
    clean, last = [], 0
    for b in bands:
        upto = whole(b.get('upto_km') if isinstance(b, dict) else None, 'Band distance (km)', 1, 5000)
        if upto <= last:
            raise RatesError('Distance bands must go up in order (each "up to" larger than the one before).')
        clean.append({'upto_km': upto, 'per_km_kobo': money(b.get('per_km'), 'Price per km')})
        last = upto
    if last < out['max_distance_km']:
        raise RatesError('The last distance band must reach the maximum distance.')
    out['distance_bands'] = clean

    wbands = data.get('weight_bands')
    if not isinstance(wbands, list) or not 1 <= len(wbands) <= 12:
        raise RatesError('Add between 1 and 12 weight bands.')
    clean, last = [], 0.0
    for b in wbands:
        try:
            upto = float(b.get('upto_kg'))
        except (TypeError, ValueError, AttributeError):
            raise RatesError('Band weight (kg) must be a number.')
        if upto <= last:
            raise RatesError('Weight bands must go up in order.')
        clean.append({'upto_kg': upto, 'surcharge_kobo': money(b.get('surcharge'), 'Weight surcharge')})
        last = upto
    if last < out['max_weight_kg']:
        raise RatesError('The last weight band must reach the maximum weight.')
    out['weight_bands'] = clean

    extras = data.get('extra_charges') or []
    if not isinstance(extras, list) or len(extras) > 6:
        raise RatesError('You can add up to 6 extra charges.')
    clean = []
    for e in extras:
        name = str(e.get('name', '')).strip()[:40] if isinstance(e, dict) else ''
        if not name:
            raise RatesError('Each extra charge needs a name.')
        if e.get('type') == 'percent':
            bps = whole(e.get('percent_bp'), f'Percent for {name} (in basis points, 100 = 1%)', 1, 10000)
            clean.append({'name': name, 'type': 'percent', 'percent_bp': bps})
        elif e.get('type') == 'fixed':
            clean.append({'name': name, 'type': 'fixed', 'amount_kobo': money(e.get('amount'), f'Amount for {name}', allow_zero=False)})
        else:
            raise RatesError(f'Extra charge {name} must be fixed or percent.')
    out['extra_charges'] = clean
    return out
