"""Trader public links (Instagram, Facebook, TikTok, WhatsApp, S-Chat, business websites): strict HTTPS-only validation."""
import re
from urllib.parse import urlsplit, urlunsplit

KINDS = ('instagram', 'facebook', 'tiktok', 'whatsapp', 'schat', 'website')
HOSTS = {
    'instagram': ('instagram.com',),
    'facebook': ('facebook.com', 'fb.com', 'fb.me'),
    'tiktok': ('tiktok.com',),
    'whatsapp': ('wa.me', 'whatsapp.com'),
}
MAX_WEBSITES, MAX_URL = 2, 300
# Link shorteners hide where a link really goes, so they are not accepted as a business website.
SHORTENERS = {'bit.ly', 'tinyurl.com', 't.co', 'goo.gl', 'cutt.ly', 'is.gd', 'ow.ly', 'rebrand.ly', 'shorturl.at', 'tiny.cc', 'rb.gy',
              'lnkd.in', 'buff.ly', 'bitly.com', 'shorte.st', 'adf.ly', 'v.gd', 't.ly'}
HOST_LABEL = re.compile(r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$')
HANDLE = re.compile(r'^@?[A-Za-z0-9._]{1,30}$')
SCHEME = re.compile(r'^[A-Za-z][A-Za-z0-9+.-]*:')


def _host_ok(host):
    labels = host.split('.')
    return len(host) <= 253 and len(labels) >= 2 and labels[-1].isalpha() and len(labels[-1]) >= 2 and all(HOST_LABEL.match(l) and not l.startswith('xn--') for l in labels)


def _matches(host, domains):
    return any(host == d or host.endswith('.' + d) for d in domains)


def clean_link(kind, raw):
    """Return (clean_https_url, error). Accepts a full https:// link, or a handle / phone number for the social kinds."""
    if kind not in KINDS:
        return None, 'That kind of link is not supported.'
    text = str(raw or '').strip()
    if kind == 'whatsapp' and re.fullmatch(r'\+?[0-9][0-9 ()-]{5,20}', text):
        digits = re.sub(r'\D', '', text)
        if digits.startswith('0') or not 7 <= len(digits) <= 15:      # wa.me needs the country code, so a local 080... number is not guessed
            return None, 'Enter your WhatsApp number with its country code, for example +2348012345678.'
        return f'https://wa.me/{digits}', None
    if not text or len(text) > MAX_URL or re.search(r'[\s\x00-\x1f\x7f<>"\'\\]', text):
        return None, 'Enter a valid link.'
    if kind in ('instagram', 'tiktok', 'facebook') and HANDLE.match(text) and ('.' not in text or text.startswith('@')):
        name = text.lstrip('@')
        return {'instagram': f'https://www.instagram.com/{name}', 'tiktok': f'https://www.tiktok.com/@{name}', 'facebook': f'https://www.facebook.com/{name}'}[kind], None
    if SCHEME.match(text) and not text.lower().startswith('https://'):
        return None, 'Only secure https:// links are allowed.'
    if not SCHEME.match(text):
        if not re.match(r'^[A-Za-z0-9.-]+\.[A-Za-z]{2,}(/|$|\?)', text):
            return None, 'Enter a valid link, starting with https://'
        text = 'https://' + text
    try:
        parts = urlsplit(text)
        host = (parts.hostname or '').lower()
        port = parts.port
    except ValueError:
        return None, 'Enter a valid link.'
    if parts.scheme != 'https' or not host or parts.username or parts.password or port not in (None, 443):
        return None, 'Only secure https:// links are allowed.'
    if not host.isascii() or not _host_ok(host) or re.fullmatch(r'[0-9.]+', host) or host in ('localhost',):
        return None, 'Enter a valid website address.'
    if kind in HOSTS:
        if not _matches(host, HOSTS[kind]):
            return None, f'That does not look like a {kind.capitalize()} link.'
    elif host in SHORTENERS or any(host.endswith('.' + s) for s in SHORTENERS):
        return None, 'Shortened links are not accepted. Use the full address of your page.'
    path = parts.path.rstrip('/') if not parts.query else parts.path
    return urlunsplit(('https', host, path, parts.query, '')), None


def clean_link_list(items):
    """Validate a whole list of {kind, url}. Returns (list_of_clean_dicts, error)."""
    if items in (None, ''):
        return [], None
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        return None, 'The links were not understood.'
    if len(items) > len(HOSTS) + 1 + MAX_WEBSITES:      # the social links, one S-Chat link and the websites
        return None, 'Too many links.'
    out, seen, websites = [], set(), 0
    for item in items:
        kind = str(item.get('kind', '')).lower()
        url, error = clean_link(kind, item.get('url'))
        if error:
            return None, f'{kind.capitalize() or "Link"}: {error}'
        if url in seen:
            continue
        if kind == 'website':
            websites += 1
            if websites > MAX_WEBSITES:
                return None, f'You can add up to {MAX_WEBSITES} websites.'
        elif any(o['kind'] == kind for o in out):
            return None, f'Add only one {kind.capitalize()} link.'
        seen.add(url)
        out.append({'kind': kind, 'url': url})
    return out, None


def domain_of(url):
    return (urlsplit(url).hostname or '').removeprefix('www.')
