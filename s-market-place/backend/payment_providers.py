"""The list of payment providers and which one serves which country.

Only the adapters in ADAPTERS can actually take money. A provider named in the Render settings that has no adapter yet is listed
as "adapter not installed" so the super admin sees why a country cannot use it. Nothing ever falls back to a different provider."""
import config
import payment_service

# name: (label, currencies it can charge in, or None for "whatever the account supports")
ADAPTERS = {'paystack': ('Paystack', {'NGN', 'GHS', 'ZAR', 'KES', 'USD'})}
KNOWN = {'paystack': 'Paystack', 'stripe': 'Stripe', 'adyen': 'Adyen', 'flutterwave': 'Flutterwave'}


def ready(name):
    """Configured on Render AND an adapter exists."""
    return bool(name and name in ADAPTERS and config.PAYMENT_PROVIDERS.get(name, {}).get('secret_key'))


def status():
    out = []
    for name, cfg in sorted(config.PAYMENT_PROVIDERS.items(), key=lambda kv: kv[1]['slot']):
        out.append({'name': name, 'label': KNOWN.get(name, name.title()), 'slot': cfg['slot'], 'secret_key': bool(cfg['secret_key']), 'public_key': bool(cfg['public_key']),
                    'webhook_secret': bool(cfg['webhook_secret']), 'adapter': name in ADAPTERS, 'ready': ready(name),
                    'currencies': sorted(ADAPTERS[name][1]) if name in ADAPTERS else []})
    return out


def provider_for_country(con, country):
    """The provider name for a country when it can really charge, else None."""
    row = con.execute('SELECT payment_provider, currency FROM country_settings WHERE country=%s AND launched', (country,)).fetchone()
    if not row or not ready(row['payment_provider']):
        return None, row['currency'] if row else None
    if row['currency'] not in ADAPTERS[row['payment_provider']][1]:
        return None, row['currency']
    return row['payment_provider'], row['currency']


def initialize(provider, order_id, reference, email, amount_minor, currency):
    if provider == 'paystack':
        return payment_service.paystack_initialize(order_id, reference, email, None, currency, amount_minor)
    raise RuntimeError('No adapter for this payment provider.')


def verify(provider, reference):
    """{'paid': bool, 'amount_minor': int, 'currency': str} or None if the provider could not be asked."""
    if provider == 'paystack':
        data = payment_service.paystack_verify(reference)
        if not data:
            return {'paid': False, 'amount_minor': 0, 'currency': ''}
        return {'paid': data.get('status') == 'success', 'amount_minor': int(data.get('amount', 0)), 'currency': data.get('currency')}
    raise RuntimeError('No adapter for this payment provider.')
