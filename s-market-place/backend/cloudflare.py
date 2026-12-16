"""Cloudflare helpers: the visitor's real IP address and the Turnstile "are you human?" check. Both are switched on by environment variables."""
import ipaddress
import logging

import requests

import config

log = logging.getLogger(__name__)

# Cloudflare's published address ranges (https://www.cloudflare.com/ips/). They change rarely; add new ones with CLOUDFLARE_EXTRA_RANGES.
CLOUDFLARE_RANGES = [
    '173.245.48.0/20', '103.21.244.0/22', '103.22.200.0/22', '103.31.4.0/22', '141.101.64.0/18', '108.162.192.0/18',
    '190.93.240.0/20', '188.114.96.0/20', '197.234.240.0/22', '198.41.128.0/17', '162.158.0.0/15', '104.16.0.0/13',
    '104.24.0.0/14', '172.64.0.0/13', '131.0.72.0/22',
    '2400:cb00::/32', '2606:4700::/32', '2803:f800::/32', '2405:b500::/32', '2405:8100::/32', '2a06:98c0::/29', '2c0f:f248::/32',
]


def _networks():
    out = []
    for text in CLOUDFLARE_RANGES + list(config.CLOUDFLARE_EXTRA_RANGES):
        try:
            out.append(ipaddress.ip_network(text, strict=False))
        except ValueError:
            log.warning('Ignoring a bad Cloudflare range: %s', text)
    return out


def _is_cloudflare(address, networks):
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(ip.version == net.version and ip in net for net in networks)


class CloudflareRealIP:
    """WSGI layer: when the request really arrived from Cloudflare, use the CF-Connecting-IP header as the visitor's address.
    A request that did not come from a Cloudflare server keeps its own address, so a forged header does nothing."""

    def __init__(self, app, enabled=None):
        self.app = app
        self.enabled = config.TRUST_CLOUDFLARE if enabled is None else enabled
        self.networks = _networks()

    def __call__(self, environ, start_response):
        if self.enabled:
            peer = environ.get('REMOTE_ADDR', '')
            claimed = (environ.get('HTTP_CF_CONNECTING_IP') or '').strip()
            if claimed and _is_cloudflare(peer, self.networks):
                try:
                    environ['REMOTE_ADDR'] = str(ipaddress.ip_address(claimed))
                except ValueError:
                    pass
        return self.app(environ, start_response)


# ----------------------------------------------------------------------------- Turnstile
SITEVERIFY_URL = 'https://challenges.cloudflare.com/turnstile/v0/siteverify'


def _siteverify(token, ip):
    """Ask Cloudflare whether the token is genuine. (Separate function so tests can replace it.)"""
    payload = {'secret': config.TURNSTILE_SECRET_KEY, 'response': token}
    if ip:
        payload['remoteip'] = ip
    reply = requests.post(SITEVERIFY_URL, data=payload, timeout=8)
    reply.raise_for_status()
    return reply.json()


def check_turnstile(data, ip):
    """None when the visitor may continue; otherwise (message, status). Does nothing while Turnstile is switched off."""
    if not config.TURNSTILE_ENABLED:
        return None
    token = str((data or {}).get('turnstile_token') or '').strip()
    if not token or len(token) > 2048:
        return 'Please complete the human check and try again.', 400
    try:
        result = _siteverify(token, ip)
    except (requests.RequestException, ValueError):
        # Never let the check's own outage lock every honest user out silently, but also never wave bots through: ask them to retry.
        return 'The human check is not reachable right now. Please try again in a moment.', 503
    if not result.get('success'):
        return 'The human check failed. Please try again.', 400
    return None
