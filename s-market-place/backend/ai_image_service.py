"""Stech AI image studio: settings, per-product attempt limit and the (not yet connected) provider.

Rules
- The whole service and each tool are OFF until an admin switches them on, and a tool also needs a connected provider.
- The provider is chosen with AI_IMAGE_PROVIDER and needs its own key on Render (never in the frontend). A provider
  without its key is OFF and never falls back to another company. No adapter is connected yet, so generation answers
  "not connected" and never uses an attempt.
- Limit: N accepted jobs per trader per product listing (default 3). The count is raised in ONE atomic statement, so two
  requests sent at the same moment cannot both take the last attempt. A failure on the provider's side gives the attempt back.
- Images stay on Cloudinary (the original is never replaced; a result only becomes the product photo when the trader taps Use).
"""
import os
import re

TOOLS = ('rebrand', 'upscale', 'background', 'effects')
PRESETS = ('enhance', 'rebrand', 'background', 'effects', 'upscale')
DEFAULTS = {'enabled': False, 'max_tries': 3, 'max_prompt': 200, 'features': {t: False for t in TOOLS}}
_REF = re.compile(r'^(\d{1,12}|draft-[A-Za-z0-9]{6,30})$')       # a product id, or a token for a product that is not saved yet
_URL = re.compile(r'https?://|www\.', re.I)

# name -> callable(job) -> result image url. Add an adapter here once a provider is chosen; keys come from Render only.
ADAPTERS = {}


class NotConnected(Exception):
    """No image provider is connected."""


class ProviderFailed(Exception):
    """The provider was reached but could not make the picture."""


def provider_name():
    return os.environ.get('AI_IMAGE_PROVIDER', '').strip().lower()


def provider_ready():
    name = provider_name()
    return bool(name in ADAPTERS and os.environ.get('AI_IMAGE_API_KEY', '').strip())


def valid_ref(ref):
    return isinstance(ref, str) and bool(_REF.match(ref))


def get_settings(con):
    row = con.execute('SELECT enabled, max_tries, max_prompt, features FROM ai_image_settings WHERE id=1').fetchone()
    if not row:
        return dict(DEFAULTS)
    features = {t: bool((row['features'] or {}).get(t)) for t in TOOLS}
    return {'enabled': bool(row['enabled']), 'max_tries': int(row['max_tries']), 'max_prompt': int(row['max_prompt']), 'features': features}


def remaining(con, trader_id, ref, settings):
    row = con.execute('SELECT used FROM ai_image_usage WHERE trader_id=%s AND product_ref=%s', (trader_id, ref)).fetchone()
    return max(0, settings['max_tries'] - (row['used'] if row else 0))


def take_attempt(con, trader_id, ref, limit):
    """Use one attempt. True when there was one left. A single statement, so the limit cannot be beaten by parallel requests."""
    con.execute('INSERT INTO ai_image_usage(trader_id, product_ref, used) VALUES (%s,%s,0) ON CONFLICT DO NOTHING', (trader_id, ref))
    row = con.execute('UPDATE ai_image_usage SET used = used + 1 WHERE trader_id=%s AND product_ref=%s AND used < %s RETURNING used',
                      (trader_id, ref, limit)).fetchone()
    return row is not None


def give_back_attempt(con, trader_id, ref):
    con.execute('UPDATE ai_image_usage SET used = GREATEST(0, used - 1) WHERE trader_id=%s AND product_ref=%s', (trader_id, ref))


def clean_prompt(text, limit):
    """Trim and check the trader's words. Links are refused (they could point the model at someone else's picture)."""
    text = ' '.join(str(text or '').split())
    if len(text) > limit:
        raise ValueError(f'Keep the prompt under {limit} characters.')
    if _URL.search(text):
        raise ValueError('Links are not allowed in the prompt.')
    return text


def run(job):
    """Hand one job to the connected provider and return the result address."""
    if not provider_ready():
        raise NotConnected()
    return ADAPTERS[provider_name()](job)
