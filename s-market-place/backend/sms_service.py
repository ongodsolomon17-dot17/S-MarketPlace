"""Sending text messages (SMS) through the company chosen with SMS_PROVIDER on Render.

Two kinds of provider:
  * "send"   - we make the 6-digit code ourselves (stored hashed, expires, attempt-limited) and the company only delivers the text.
  * "verify" - the company makes and checks the code itself (twilio_verify).
A chosen provider without its keys is OFF. It never falls back to another company. Keys are read only from environment variables.
Nothing here ever raises to the caller and no provider error text or code is ever shown to a visitor or written to the logs.
"""
import logging
import re

import requests

import config

log = logging.getLogger(__name__)
TIMEOUT = 10
E164 = re.compile(r'^\+[1-9]\d{7,14}$')


def _need(*names):
    return lambda: all(getattr(config, n) for n in names)


def _https(url):
    return url.startswith('https://')


# ------------------------------------------------------------------------------------------- the companies
def _twilio_send(phone, text):
    sender = config.SMS_SENDER
    data = {'To': phone, 'Body': text}
    data['MessagingServiceSid' if sender.startswith('MG') else 'From'] = sender
    r = requests.post(f'https://api.twilio.com/2010-04-01/Accounts/{config.SMS_ACCOUNT}/Messages.json', data=data,
                      auth=(config.SMS_ACCOUNT, config.SMS_API_SECRET), timeout=TIMEOUT)
    return r.status_code in (200, 201)


def _twilio_verify_start(phone):
    r = requests.post(f'https://verify.twilio.com/v2/Services/{config.SMS_SERVICE_ID}/Verifications', data={'To': phone, 'Channel': 'sms'},
                      auth=(config.SMS_ACCOUNT, config.SMS_API_SECRET), timeout=TIMEOUT)
    return r.status_code in (200, 201)


def _twilio_verify_check(phone, code):
    r = requests.post(f'https://verify.twilio.com/v2/Services/{config.SMS_SERVICE_ID}/VerificationCheck', data={'To': phone, 'Code': code},
                      auth=(config.SMS_ACCOUNT, config.SMS_API_SECRET), timeout=TIMEOUT)
    return r.status_code == 200 and r.json().get('status') == 'approved'


def _vonage_send(phone, text):
    r = requests.post('https://rest.nexmo.com/sms/json', timeout=TIMEOUT, data={
        'api_key': config.SMS_API_KEY, 'api_secret': config.SMS_API_SECRET, 'to': phone.lstrip('+'),
        'from': config.SMS_SENDER, 'text': text})
    msgs = r.json().get('messages') or [{}] if r.status_code == 200 else [{}]
    return msgs[0].get('status') == '0'


def _termii_send(phone, text):
    base = config.SMS_BASE_URL if _https(config.SMS_BASE_URL) else 'https://api.ng.termii.com'
    r = requests.post(f'{base}/api/sms/send', timeout=TIMEOUT, json={
        'to': phone.lstrip('+'), 'from': config.SMS_SENDER, 'sms': text, 'type': 'plain', 'channel': 'generic', 'api_key': config.SMS_API_KEY})
    return r.status_code == 200 and bool(r.json().get('message_id') or str(r.json().get('code', '')).lower() == 'ok')


def _africastalking_send(phone, text):
    base = config.SMS_BASE_URL if _https(config.SMS_BASE_URL) else 'https://api.africastalking.com'
    data = {'username': config.SMS_ACCOUNT, 'to': phone, 'message': text}
    if config.SMS_SENDER:
        data['from'] = config.SMS_SENDER
    r = requests.post(f'{base}/version1/messaging', data=data, timeout=TIMEOUT, headers={'apiKey': config.SMS_API_KEY, 'Accept': 'application/json'})
    if r.status_code not in (200, 201):
        return False
    recipients = (r.json().get('SMSMessageData') or {}).get('Recipients') or [{}]
    return recipients[0].get('statusCode') in (100, 101, 102)


def _infobip_send(phone, text):
    r = requests.post(f'{config.SMS_BASE_URL}/sms/2/text/advanced', timeout=TIMEOUT, headers={'Authorization': f'App {config.SMS_API_KEY}'},
                      json={'messages': [{'from': config.SMS_SENDER, 'destinations': [{'to': phone.lstrip('+')}], 'text': text}]})
    return 200 <= r.status_code < 300


def _console_send(phone, text):
    print(f'\n[LOCAL_DEV sms] To: {phone}\n{text}\n', flush=True)
    return True


# name -> (kind, readiness check, send function, verify-start, verify-check)
PROVIDERS = {
    'twilio': ('send', _need('SMS_ACCOUNT', 'SMS_API_SECRET', 'SMS_SENDER'), _twilio_send, None, None),
    'twilio_verify': ('verify', _need('SMS_ACCOUNT', 'SMS_API_SECRET', 'SMS_SERVICE_ID'), None, _twilio_verify_start, _twilio_verify_check),
    'vonage': ('send', _need('SMS_API_KEY', 'SMS_API_SECRET', 'SMS_SENDER'), _vonage_send, None, None),
    'termii': ('send', _need('SMS_API_KEY', 'SMS_SENDER'), _termii_send, None, None),
    'africastalking': ('send', _need('SMS_ACCOUNT', 'SMS_API_KEY'), _africastalking_send, None, None),
    'infobip': ('send', lambda: bool(config.SMS_API_KEY and config.SMS_SENDER and _https(config.SMS_BASE_URL)), _infobip_send, None, None),
}


def _name():
    """The chosen provider. 'console' (prints the text in the terminal) exists only for LOCAL_DEV and never on Render."""
    if config.SMS_PROVIDER == 'console':
        return 'console' if config.local_dev_active() else ''
    return config.SMS_PROVIDER


def enabled():
    name = _name()
    if name == 'console':
        return True
    entry = PROVIDERS.get(name)
    return bool(entry and entry[1]())


def provider_kind():
    name = _name()
    return 'send' if name == 'console' else (PROVIDERS.get(name) or ('send',))[0]


def provider_name():
    return _name() if enabled() else ''


def valid_phone(phone):
    return bool(E164.match(str(phone or '')))


def mask(phone):
    phone = str(phone or '')
    return f'{phone[:4]}{"•" * max(len(phone) - 7, 0)}{phone[-3:]}' if len(phone) > 7 else '•••'


def _safe(fn, *args):
    try:
        return bool(fn(*args))
    except Exception:                           # noqa: BLE001 - network, JSON or key errors: report failure, never the details
        log.warning('SMS provider %s call failed', config.SMS_PROVIDER)
        return False


def send_text(phone, text):
    """Deliver a text. True only when the company accepted it."""
    if not enabled() or not valid_phone(phone):
        return False
    name = _name()
    return _safe(_console_send if name == 'console' else PROVIDERS[name][2], phone, text)


def verify_start(phone):
    if not enabled() or provider_kind() != 'verify' or not valid_phone(phone):
        return False
    return _safe(PROVIDERS[_name()][3], phone)


def verify_check(phone, code):
    if not enabled() or provider_kind() != 'verify' or not valid_phone(phone) or not re.fullmatch(r'\d{4,10}', str(code)):
        return False
    return _safe(PROVIDERS[_name()][4], phone, str(code))
