"""Countries: dial codes, currencies, phone numbers in international form, and who may see whose shop.

The catalogue below is only a starting list for the super admin's "Add country" picker. What is live is whatever is in the
country_settings table (Nigeria is always there)."""
import re
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from flask import request

# code: (name, dial code, currency, symbol, minor-unit digits)
CATALOGUE = {
    'ng': ('Nigeria', '234', 'NGN', '₦', 2), 'gh': ('Ghana', '233', 'GHS', 'GH₵', 2), 'ke': ('Kenya', '254', 'KES', 'KSh', 2),
    'za': ('South Africa', '27', 'ZAR', 'R', 2), 'tz': ('Tanzania', '255', 'TZS', 'TSh', 2), 'ug': ('Uganda', '256', 'UGX', 'USh', 0),
    'rw': ('Rwanda', '250', 'RWF', 'FRw', 0), 'et': ('Ethiopia', '251', 'ETB', 'Br', 2), 'eg': ('Egypt', '20', 'EGP', 'E£', 2),
    'ma': ('Morocco', '212', 'MAD', 'MAD', 2), 'sn': ('Senegal', '221', 'XOF', 'CFA', 0), 'ci': ('Côte d’Ivoire', '225', 'XOF', 'CFA', 0),
    'cm': ('Cameroon', '237', 'XAF', 'FCFA', 0), 'bj': ('Benin', '229', 'XOF', 'CFA', 0), 'tg': ('Togo', '228', 'XOF', 'CFA', 0),
    'zm': ('Zambia', '260', 'ZMW', 'ZK', 2), 'zw': ('Zimbabwe', '263', 'USD', '$', 2), 'bw': ('Botswana', '267', 'BWP', 'P', 2),
    'gb': ('United Kingdom', '44', 'GBP', '£', 2), 'us': ('United States', '1', 'USD', '$', 2), 'ca': ('Canada', '1', 'CAD', 'CA$', 2),
    'ie': ('Ireland', '353', 'EUR', '€', 2), 'fr': ('France', '33', 'EUR', '€', 2), 'de': ('Germany', '49', 'EUR', '€', 2),
    'ae': ('United Arab Emirates', '971', 'AED', 'AED', 2), 'in': ('India', '91', 'INR', '₹', 2),
}
DEFAULT_COUNTRY = 'ng'
ZERO_DECIMAL = {'UGX', 'RWF', 'XOF', 'XAF', 'JPY', 'KRW'}


def valid_code(code):
    code = str(code or '').strip().lower()
    return code if re.fullmatch(r'[a-z]{2}', code) else None


def country_row(con, code):
    code = valid_code(code)
    return con.execute('SELECT * FROM country_settings WHERE country=%s', (code,)).fetchone() if code else None


def public_list(con):
    """What the sign-up form and settings show: only countries the super admin has switched on."""
    rows = con.execute('SELECT country, name, dial_code, currency, currency_symbol, currency_decimals FROM country_settings WHERE launched ORDER BY name').fetchall()
    cards = {r['country'] for r in con.execute('SELECT country FROM domestic_delivery_rates WHERE enabled').fetchall()}
    return [{'code': r['country'], 'name': r['name'], 'dial': r['dial_code'], 'currency': r['currency'], 'symbol': r['currency_symbol'], 'decimals': r['currency_decimals'],
             'domestic_card': r['country'] in cards and r['country'] != 'ng'} for r in rows]


# ----------------------------------------------------------------------------- phone numbers
def normalise_phone(country_row_, national):
    """(+E.164 string, None) or (None, error). The person types the number without the country code; a leading 0 is dropped."""
    digits = re.sub(r'\D', '', str(national or ''))
    if not digits:
        return '', None
    dial = country_row_['dial_code']
    if digits.startswith(dial) and len(digits) > len(dial) + 6 and str(national).strip().startswith('+'):
        digits = digits[len(dial):]
    digits = digits.lstrip('0')
    if country_row_['country'] == 'ng' and len(digits) != 10:
        return None, 'Enter your Nigerian number without the +234, for example 803 123 4567.'
    if not 6 <= len(digits) <= 12:
        return None, 'Enter a valid phone number for the country you chose.'
    return f'+{dial}{digits}', None


# ----------------------------------------------------------------------------- who sees what
def viewer_country(user=None):
    """The shopper's country: their account's, else ?country= / X-Country from a visitor, else the default."""
    if user and user.get('country'):
        return valid_code(user['country']) or DEFAULT_COUNTRY
    return valid_code(request.args.get('country') or request.headers.get('X-Country')) or DEFAULT_COUNTRY


def visible_sql(country, shop_alias='u', product_alias='p'):
    """SQL (safe: the code is validated letters) that keeps a product only if the shop is in the shopper's country or approved to sell there."""
    c = valid_code(country) or DEFAULT_COUNTRY
    return (f"({shop_alias}.country = '{c}' OR EXISTS (SELECT 1 FROM cross_border_requests cb WHERE cb.trader_id = {product_alias}.trader_id "
            f"AND cb.dest_country = '{c}' AND cb.status = 'approved'))")


def can_buy_from(con, buyer_country, trader_id):
    """Hard check used at checkout: same country, or an approved corridor."""
    row = con.execute("SELECT country FROM users WHERE id=%s", (trader_id,)).fetchone()
    if not row:
        return False
    if row['country'] == buyer_country:
        return True
    return bool(con.execute("SELECT 1 FROM cross_border_requests WHERE trader_id=%s AND dest_country=%s AND status='approved'", (trader_id, buyer_country)).fetchone())


# ----------------------------------------------------------------------------- money
def fx_rate(con, base, quote):
    """(rate, margin_pct) to turn 1 `base` into `quote` currency, or None when the super admin has not set it."""
    if base == quote:
        return Decimal('1'), Decimal('0')
    row = con.execute('SELECT rate, margin_pct FROM fx_rates WHERE base=%s AND quote=%s', (base, quote)).fetchone()
    return (Decimal(row['rate']), Decimal(row['margin_pct'])) if row else None


def to_minor(amount, currency):
    scale = 0 if currency in ZERO_DECIMAL else 2
    return int((Decimal(str(amount)) * (10 ** scale)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def convert_minor(amount, base, quote, rate, margin_pct):
    """Convert an amount (major units) from `base` to `quote`, adding the margin, rounding UP to the smallest unit the buyer can pay."""
    scale = 0 if quote in ZERO_DECIMAL else 2
    value = Decimal(str(amount)) * rate * (1 + margin_pct / 100) * (10 ** scale)
    return int(value.quantize(Decimal('1'), rounding=ROUND_CEILING))


def minor_to_major(minor, currency):
    return Decimal(int(minor)) / (1 if currency in ZERO_DECIMAL else 100)


def scoped(sql, marker=' WHERE p.is_active'):
    """Add the "shoppers only see their country's shops, plus shops approved for it" rule right after `marker` in a product query."""
    from auth import current_user
    assert marker in sql
    return sql.replace(marker, marker + ' AND ' + visible_sql(viewer_country(current_user())), 1)


# ----------------------------------------------------------------------------- showing prices in the shopper's money
_CACHE = {'at': 0, 'countries': {}, 'fx': {}}


def _tables():
    """Currencies and exchange rates, refreshed at most once a minute (product lists call this for every card)."""
    import time
    if time.time() - _CACHE['at'] > 60:
        from database import db
        with db() as con:
            _CACHE['countries'] = {r['country']: r for r in con.execute('SELECT country, name, currency, currency_symbol FROM country_settings').fetchall()}
            _CACHE['fx'] = {(r['base'], r['quote']): (Decimal(r['rate']), Decimal(r['margin_pct'])) for r in con.execute('SELECT base, quote, rate, margin_pct FROM fx_rates').fetchall()}
        _CACHE['at'] = time.time()
    return _CACHE


def refresh_tables():
    _CACHE['at'] = 0


def localise(product):
    """Add the shop's currency and, when the shopper is in another country, the price in THEIR currency (rounded up, margin included)."""
    from flask import has_request_context
    shop = product.get('shop_country') or DEFAULT_COUNTRY
    t = _tables()
    origin = t['countries'].get(shop)
    product['currency'], product['symbol'] = (origin['currency'], origin['currency_symbol']) if origin else ('NGN', '₦')
    if not has_request_context():
        return product
    from auth import current_user
    viewer = viewer_country(current_user())
    if viewer == shop or viewer not in t['countries'] or not origin:
        return product
    dest = t['countries'][viewer]
    fx = t['fx'].get((origin['currency'], dest['currency'])) if origin['currency'] != dest['currency'] else (Decimal('1'), Decimal('0'))
    if not fx:
        return product
    product['cross_border'] = True
    product['ships_from'] = origin['name']
    product['buyer_currency'], product['buyer_symbol'] = dest['currency'], dest['currency_symbol']
    product['buyer_price'] = float(minor_to_major(convert_minor(product['price'], origin['currency'], dest['currency'], fx[0], fx[1]), dest['currency']))
    if product.get('original_price') is not None:
        product['buyer_original_price'] = float(minor_to_major(convert_minor(product['original_price'], origin['currency'], dest['currency'], fx[0], fx[1]), dest['currency']))
    return product
