"""The list of payment providers and which one serves which country.

Only the adapters in ADAPTERS can actually take money. A provider named in the Render settings that has no adapter yet is listed
as "adapter not installed" so the super admin sees why a country cannot use it. Nothing ever falls back to a different provider."""
import config
import payment_service

# name: (label, currencies it can charge in, or None for "whatever the account supports")
ADAPTERS = {'paystack': ('Paystack', {'NGN', 'GHS', 'ZAR', 'KES', 'USD'})}
# Where each provider can look up banks and verify account names: our country code -> the provider's country name.
PAYOUT_COUNTRIES = {'paystack': {'ng': 'nigeria', 'gh': 'ghana', 'za': 'south africa', 'ke': 'kenya'}}
# Which providers can run recurring subscriptions, and in which currencies (Paystack plans are made per currency).
SUBSCRIPTION_CURRENCIES = {'paystack': {'NGN', 'GHS', 'ZAR', 'KES', 'USD'}}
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


def payout_country_name(provider, country):
    """The provider's name for a country (e.g. 'ghana'), or None when it cannot serve payouts there."""
    return PAYOUT_COUNTRIES.get(provider, {}).get(country)


def banks(provider, bank_country):
    if provider == 'paystack':
        return payment_service.paystack_banks(bank_country)
    raise RuntimeError('No adapter for this payment provider.')


def resolve_account(provider, number, bank_code):
    """The account holder's name, or None."""
    if provider == 'paystack':
        return payment_service.paystack_resolve_account(number, bank_code)
    raise RuntimeError('No adapter for this payment provider.')


def transfer_supported(provider, currency):
    """Can we send money out automatically through this provider in this currency?"""
    return provider == 'paystack' and ready(provider) and currency in payment_service.RECIPIENT_TYPES


def create_transfer(provider, *, name, number, bank_code, currency, amount_minor, reference, reason):
    """Register the recipient and start the transfer. Returns {'status', 'transfer_code'}. Raises payment_service.TransferUnknown / TransferRefused."""
    if provider == 'paystack':
        recipient = payment_service.paystack_create_recipient(name, number, bank_code, currency)
        return payment_service.paystack_transfer(amount_minor, recipient, reference, reason, currency)
    raise payment_service.TransferRefused('No transfer adapter for this provider.')


def transfer_status(provider, reference):
    if provider == 'paystack':
        return payment_service.paystack_transfer_verify(reference)
    raise payment_service.TransferUnknown('No transfer adapter for this provider.')


def payout_rules(con, country):
    """What this country's traders can do about payouts: {'open', 'provider', 'currency', 'bank_country', 'min', 'max', 'resolve', 'min_payout'} or None."""
    row = con.execute('SELECT * FROM country_settings WHERE country=%s', (country,)).fetchone()
    if not row:
        return None
    provider = row['payment_provider']
    is_open = bool(row['payouts_open'] and ready(provider) and row['payout_bank_country'] and payout_country_name(provider, country))
    return {'open': is_open, 'provider': provider, 'currency': row['currency'], 'symbol': row['currency_symbol'], 'bank_country': row['payout_bank_country'],
            'min': row['account_min'], 'max': row['account_max'], 'resolve': row['resolve_accounts'],
            'min_payout': row['min_payout']}


def supports_subscriptions(provider, currency):
    return currency in SUBSCRIPTION_CURRENCIES.get(provider, ())
