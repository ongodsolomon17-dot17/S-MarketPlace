"""Sending email through Resend. If Resend is not set up, nothing is sent and the caller is told (the app keeps working)."""
import logging

import requests

import config

log = logging.getLogger(__name__)


def email_ready():
    return bool(config.RESEND_API_KEY and config.RESEND_FROM_EMAIL) or config.local_dev_active()


def send_email(to, subject, text):
    """Send a plain-text email. Returns True only when Resend accepted it. Never raises."""
    if config.local_dev_active() and not (config.RESEND_API_KEY and config.RESEND_FROM_EMAIL):
        print(f'\n[LOCAL_DEV email] To: {to}\nSubject: {subject}\n{text}\n', flush=True)    # read the code here instead of an inbox
        return True
    if not email_ready():
        log.warning('Email not configured (RESEND_API_KEY / RESEND_FROM_EMAIL): "%s" was not sent', subject)
        return False
    try:
        response = requests.post('https://api.resend.com/emails', timeout=10,
                                 headers={'Authorization': f'Bearer {config.RESEND_API_KEY}'},
                                 json={'from': config.RESEND_FROM_EMAIL, 'to': [to], 'subject': subject, 'text': text})
        if response.status_code >= 300:
            log.warning('Resend refused an email (%s): %s', response.status_code, response.text[:300])   # the reason is in the body
            return False
        return True
    except requests.RequestException:
        log.exception('Could not reach Resend')
        return False
