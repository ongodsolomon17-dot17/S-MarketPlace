"""Talking to Paystack (the payment provider). Amounts are in naira; Paystack counts in kobo."""
import hashlib
import hmac

import requests

import config
from helpers import to_kobo

PAYSTACK_API = 'https://api.paystack.co'


def _headers():
    return {'Authorization': f'Bearer {config.PAYSTACK_SECRET_KEY}'}


def paystack_initialize(order_id, reference, email, total, currency='NGN', amount_minor=None):
    """Ask Paystack to create a payment page for this order. Returns the page's URL. `amount_minor` (kobo, pesewas...) wins over `total` when given."""
    response = requests.post(f'{PAYSTACK_API}/transaction/initialize', headers=_headers(), timeout=15, json={
        'email': email, 'amount': amount_minor if amount_minor is not None else to_kobo(total), 'currency': currency, 'reference': reference,
        'callback_url': config.PAYMENT_RETURN_URL, 'metadata': {'order_id': order_id}})
    body = response.json()
    if not response.ok or not body.get('status'):
        raise RuntimeError(body.get('message', 'Paystack refused the request'))
    return body['data']['authorization_url']


def paystack_sync_subscription_plan(plan, price_ngn, plan_code=None, currency='NGN', amount_minor=None):
    """Create or update a Paystack recurring plan and return its plan code."""
    intervals = {
        'monthly': 'monthly',
        'yearly': 'annually'
    }
    if plan not in intervals:
        raise ValueError('Choose a monthly or yearly subscription plan.')

    payload = {
        'name': f'STECH MART {plan.title()} subscription',
        'amount': amount_minor if amount_minor is not None else to_kobo(price_ngn),
        'interval': intervals[plan],
        'currency': currency,
        'send_invoices': False,
        'send_sms': False
    }

    if plan_code:
        payload['update_existing_subscriptions'] = False
        response = requests.put(
            f'{PAYSTACK_API}/plan/{plan_code}',
            headers=_headers(),
            timeout=15,
            json=payload
        )
    else:
        response = requests.post(
            f'{PAYSTACK_API}/plan',
            headers=_headers(),
            timeout=15,
            json=payload
        )

    body = response.json()
    if not response.ok or not body.get('status'):
        raise RuntimeError(body.get('message', 'Paystack could not sync the subscription plan.'))

    if plan_code:
        return plan_code

    created_code = (body.get('data') or {}).get('plan_code')
    if not created_code:
        raise RuntimeError('Paystack created the plan but did not return its plan code.')

    return created_code

def paystack_disable_subscription(subscription_code, email_token):
    """Ask Paystack to stop renewing a subscription."""
    response = requests.post(
        f'{PAYSTACK_API}/subscription/disable',
        headers=_headers(),
        timeout=15,
        json={
            'code': subscription_code,
            'token': email_token
        }
    )
    body = response.json()

    if not response.ok or not body.get('status'):
        raise RuntimeError(
            body.get('message', 'Paystack could not disable the subscription.')
        )

    return True

def paystack_initialize_trader_subscription(
    trader_id,
    reference,
    email,
    amount_ngn,
    plan_code=None,
    currency='NGN',
    amount_minor=None
):
    """Create Paystack checkout for a one-time or recurring trader subscription."""
    payload = {
        'email': email,
        'amount': amount_minor if amount_minor is not None else to_kobo(amount_ngn),
        'currency': currency,
        'reference': reference,
        'callback_url': config.PAYMENT_RETURN_URL,
        'metadata': {
            'type': 'trader_subscription',
            'trader_id': trader_id
        }
    }

    if plan_code:
        payload['plan'] = plan_code

    response = requests.post(
        f'{PAYSTACK_API}/transaction/initialize',
        headers=_headers(),
        timeout=15,
        json=payload
    )
    body = response.json()

    if not response.ok or not body.get('status'):
        raise RuntimeError(
            body.get('message', 'Paystack refused the subscription payment.')
        )

    authorization_url = (body.get('data') or {}).get('authorization_url')
    if not authorization_url:
        raise RuntimeError('Paystack did not return a checkout link.')

    return authorization_url


def paystack_verify(reference):
    """Ask Paystack whether a payment really succeeded (the browser's word is never trusted)."""
    response = requests.get(f'{PAYSTACK_API}/transaction/verify/{reference}', headers=_headers(), timeout=15)
    body = response.json()
    return body.get('data') if response.ok and body.get('status') else None


def webhook_signature_is_valid(raw_body, signature):
    """Check that a webhook call really came from Paystack (HMAC-SHA512 of the body with our secret key)."""
    expected = hmac.new(config.PAYSTACK_SECRET_KEY.encode(), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(signature.encode(), expected.encode())


def paystack_banks(country='nigeria'):
    """The list of banks Paystack supports in a country: [{'name': ..., 'code': ...}, ...]."""
    response = requests.get(f'{PAYSTACK_API}/bank', params={'country': country, 'perPage': 200}, headers=_headers(), timeout=15)
    body = response.json()
    if not response.ok or not body.get('status'):
        raise RuntimeError(body.get('message', 'Paystack could not list the banks'))
    return [{'name': bank['name'], 'code': bank['code']} for bank in body['data'] if bank.get('code')]


def paystack_resolve_account(account_number, bank_code):
    """Ask Paystack who owns a bank account. Returns the account holder's name, or None if it does not exist."""
    response = requests.get(f'{PAYSTACK_API}/bank/resolve', params={'account_number': account_number, 'bank_code': bank_code},
                            headers=_headers(), timeout=15)
    body = response.json()
    if not response.ok or not body.get('status'):
        return None
    return body['data'].get('account_name')


# ---------------------------------------------------------------------------- transfers (paying traders out of the provider balance)
class TransferUnknown(Exception):
    """We cannot tell whether the provider created the transfer (timeout, 5xx, duplicate reference). Ask it by reference, never send again."""


class TransferRefused(Exception):
    """The provider clearly did not create the transfer. The message is safe to show to admins."""


RECIPIENT_TYPES = {'NGN': 'nuban', 'GHS': 'ghipss', 'ZAR': 'basa'}      # Paystack recipient types by currency


def _post_json(path, payload):
    try:
        response = requests.post(f'{PAYSTACK_API}{path}', json=payload, headers=_headers(), timeout=20)
    except requests.RequestException as exc:
        raise TransferUnknown('no answer from the provider') from exc
    try:
        body = response.json()
    except ValueError:
        body = {}
    return response, body


def paystack_create_recipient(name, account_number, bank_code, currency):
    """Register the bank account as a transfer recipient. Returns the recipient code."""
    kind = RECIPIENT_TYPES.get(currency)
    if not kind:
        raise TransferRefused(f'Transfers in {currency} are not supported yet.')
    response, body = _post_json('/transferrecipient', {'type': kind, 'name': name[:100], 'account_number': account_number, 'bank_code': bank_code, 'currency': currency})
    if response.ok and body.get('status'):
        return body['data']['recipient_code']
    if response.status_code >= 500:
        raise TransferUnknown('provider error')      # no money has moved yet, but stay on the safe side
    raise TransferRefused(str(body.get('message', 'The provider did not accept the bank account'))[:200])


def paystack_transfer(amount_minor, recipient_code, reference, reason, currency):
    """Send money from the provider balance. Returns {'status': ..., 'transfer_code': ...}."""
    response, body = _post_json('/transfer', {'source': 'balance', 'amount': int(amount_minor), 'recipient': recipient_code,
                                              'reference': reference, 'reason': reason[:100], 'currency': currency})
    message = str(body.get('message', ''))
    if response.ok and body.get('status'):
        data = body.get('data') or {}
        return {'status': data.get('status', ''), 'transfer_code': data.get('transfer_code', '')}
    if response.status_code >= 500 or 'duplicate' in message.lower():
        raise TransferUnknown(message or 'provider error')
    raise TransferRefused(message[:200] or 'The provider refused the transfer')


def paystack_transfer_verify(reference):
    """The provider's view of one transfer: {'status', 'amount_minor', 'currency', 'transfer_code'}, {} when it has no such transfer."""
    try:
        response = requests.get(f'{PAYSTACK_API}/transfer/verify/{reference}', headers=_headers(), timeout=15)
    except requests.RequestException as exc:
        raise TransferUnknown('no answer from the provider') from exc
    if response.status_code == 404:
        return {}
    body = response.json() if response.content else {}
    if not response.ok or not body.get('status'):
        raise TransferUnknown(str(body.get('message', 'provider error')))
    data = body.get('data') or {}
    return {'status': data.get('status', ''), 'amount_minor': int(data.get('amount', 0)), 'currency': data.get('currency', ''),
            'transfer_code': data.get('transfer_code', '')}
