"""Stech AI image studio: settings, per-trader edit tokens and the image providers.

Rules
- The whole service and each tool are OFF until an admin switches them on, and a tool also needs a connected provider.
- Providers are chosen on Render, never in the frontend:
    AI_IMAGE_PROVIDER=openai                  the provider used for every tool
    AI_IMAGE_PROVIDER_REBRAND=gemini          (optional) a different provider for one tool: REBRAND, UPSCALE, BACKGROUND, EFFECTS
    AI_IMAGE_KEY_OPENAI=...  AI_IMAGE_KEY_GEMINI=...      one key per provider
    AI_IMAGE_MODEL_OPENAI=...                 (optional) model name override
  A provider without its key is OFF for the tools that use it, and a tool NEVER falls back to a different company.
- Tokens: every trader has a number of AI edits (admin sets it; subscribed traders get a bigger number). It is per trader,
  not per product. Raised in ONE atomic statement so parallel requests cannot take the last token twice.
  A failure on the provider's side gives the token back. `bonus` is where tokens earned later (e.g. by watching an ad) are added.
- Pictures stay on Cloudinary. The trader's original is never replaced; a result becomes the main photo only when they tap Use.
"""
import base64
import os
import re

import requests

TOOLS = ('rebrand', 'upscale', 'background', 'effects')
PRESETS = ('enhance', 'rebrand', 'background', 'effects', 'upscale')
DEFAULTS = {'enabled': False, 'max_tries': 3, 'max_tries_subscribed': 30, 'max_prompt': 200, 'features': {t: False for t in TOOLS}}
_URL = re.compile(r'https?://|www\.', re.I)
TIMEOUT = 100

_INSTRUCTIONS = {
    'rebrand': 'Give this product photo a polished, professional, brand-quality look suitable for an online store listing.',
    'upscale': 'Increase the sharpness, detail and apparent resolution of this product photo without changing the product.',
    'background': 'Replace the background with a clean, professional studio or lifestyle background that suits the product.',
    'effects': 'Add refined lighting, soft shadows and premium visual polish to this product photo.',
}
_PRESET_HINT = {'enhance': 'Overall enhancement.', 'rebrand': 'Premium branded look.', 'background': 'Focus on the background.',
                'effects': 'Focus on lighting and effects.', 'upscale': 'Focus on sharpness and detail.'}


class NotConnected(Exception):
    """The provider for this tool is not connected."""


class ProviderFailed(Exception):
    """The provider was reached but could not make the picture."""


def build_prompt(tool, preset, prompt):
    parts = [_INSTRUCTIONS[tool], 'Keep the product itself exactly the same: its shape, colours, labels, logos and proportions. '
             'Do not add text, watermarks or other products.']
    if preset in _PRESET_HINT:
        parts.append(_PRESET_HINT[preset])
    if prompt:
        parts.append(f'The seller also asks: "{prompt}"')
    return ' '.join(parts)


# ----------------------------------------------------------------------------- providers
def _key(name):
    return os.environ.get(f'AI_IMAGE_KEY_{name.upper()}', '').strip()


def provider_for(tool):
    """Name of the provider this tool uses ('' when none is set)."""
    return (os.environ.get(f'AI_IMAGE_PROVIDER_{tool.upper()}') or os.environ.get('AI_IMAGE_PROVIDER') or '').strip().lower()


def tool_ready(tool):
    name = provider_for(tool)
    return bool(name and name in ADAPTERS and _key(name))


def provider_summary():
    return {t: {'provider': provider_for(t) or None, 'ready': tool_ready(t)} for t in TOOLS}


def _openai(job, image, mime, key):
    response = requests.post('https://api.openai.com/v1/images/edits', headers={'Authorization': f'Bearer {key}'},
                             data={'model': os.environ.get('AI_IMAGE_MODEL_OPENAI', 'gpt-image-1'), 'prompt': job['full_prompt'], 'size': 'auto', 'n': '1'},
                             files={'image': ('photo.jpg', image, mime)}, timeout=TIMEOUT)
    if response.status_code != 200:
        raise ProviderFailed(f'openai {response.status_code}')
    item = (response.json().get('data') or [{}])[0]
    if not item.get('b64_json'):
        raise ProviderFailed('openai returned no picture')
    return base64.b64decode(item['b64_json']), 'image/png'


def _gemini(job, image, mime, key):
    model = os.environ.get('AI_IMAGE_MODEL_GEMINI', 'gemini-2.5-flash-image')
    response = requests.post(f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent', headers={'x-goog-api-key': key},
                             json={'contents': [{'parts': [{'text': job['full_prompt']}, {'inline_data': {'mime_type': mime, 'data': base64.b64encode(image).decode()}}]}],
                                   'generationConfig': {'responseModalities': ['TEXT', 'IMAGE']}}, timeout=TIMEOUT)
    if response.status_code != 200:
        raise ProviderFailed(f'gemini {response.status_code}')
    for candidate in response.json().get('candidates') or []:
        for part in (candidate.get('content') or {}).get('parts') or []:
            blob = part.get('inlineData') or part.get('inline_data')
            if blob and blob.get('data'):
                return base64.b64decode(blob['data']), blob.get('mimeType') or blob.get('mime_type') or 'image/png'
    raise ProviderFailed('gemini returned no picture')


# name -> callable(job, image_bytes, mime, key) -> (bytes, mime). Add another company here, then name it in AI_IMAGE_PROVIDER.
ADAPTERS = {'openai': _openai, 'gemini': _gemini}


def run(tool, job, image, mime):
    name = provider_for(tool)
    if not tool_ready(tool):
        raise NotConnected(tool)
    job = dict(job, full_prompt=build_prompt(tool, job.get('preset'), job.get('prompt')))
    return ADAPTERS[name](job, image, mime, _key(name))


# ----------------------------------------------------------------------------- settings and tokens
def get_settings(con):
    row = con.execute('SELECT enabled, max_tries, max_tries_subscribed, max_prompt, features FROM ai_image_settings WHERE id=1').fetchone()
    if not row:
        return dict(DEFAULTS)
    return {'enabled': bool(row['enabled']), 'max_tries': int(row['max_tries']), 'max_tries_subscribed': int(row['max_tries_subscribed']),
            'max_prompt': int(row['max_prompt']), 'features': {t: bool((row['features'] or {}).get(t)) for t in TOOLS}}


def is_subscriber(con, trader_id):
    """A trader with a paid, running subscription (a free trial or a free-for-everyone period does not count)."""
    row = con.execute("SELECT 1 FROM trader_subscriptions WHERE trader_id=%s AND status='active' AND current_period_ends_at > NOW()", (trader_id,)).fetchone()
    return row is not None


def allowance(con, trader_id, settings):
    row = con.execute('SELECT used, bonus FROM ai_image_tokens WHERE trader_id=%s', (trader_id,)).fetchone()
    subscriber = is_subscriber(con, trader_id)
    base = settings['max_tries_subscribed'] if subscriber else settings['max_tries']
    used, bonus = (row['used'], row['bonus']) if row else (0, 0)
    return {'base': base, 'total': base + bonus, 'used': used, 'remaining': max(0, base + bonus - used), 'subscriber': subscriber}


def take_token(con, trader_id, base):
    """Use one token. True when there was one left. A single statement, so the limit cannot be beaten by parallel requests."""
    con.execute('INSERT INTO ai_image_tokens(trader_id) VALUES (%s) ON CONFLICT DO NOTHING', (trader_id,))
    row = con.execute('UPDATE ai_image_tokens SET used = used + 1 WHERE trader_id=%s AND used < %s + bonus RETURNING used', (trader_id, base)).fetchone()
    return row is not None


def give_back_token(con, trader_id):
    con.execute('UPDATE ai_image_tokens SET used = GREATEST(0, used - 1) WHERE trader_id=%s', (trader_id,))


def clean_prompt(text, limit):
    """Trim and check the trader's words. Links are refused (they could point the model at someone else's picture)."""
    text = ' '.join(str(text or '').split()).replace('"', "'")
    if len(text) > limit:
        raise ValueError(f'Keep the prompt under {limit} characters.')
    if _URL.search(text):
        raise ValueError('Links are not allowed in the prompt.')
    return text


def download_url(url):
    """The same Cloudinary picture, but sent as a download."""
    return url.replace('/image/upload/', '/image/upload/fl_attachment:stech-ai-photo/', 1) if '/image/upload/' in (url or '') else url


def queue_stale_results(con):
    """AI pictures nobody used within a day are put on the clean-up list (a picture that became a product photo is protected by the usual in-use check)."""
    import image_service
    rows = con.execute("SELECT id, result_url FROM ai_image_jobs WHERE result_url IS NOT NULL AND finished_at < NOW() - INTERVAL '1 day' LIMIT 50").fetchall()
    for row in rows:
        image_service.queue_image_deletion(con, row['result_url'])
        con.execute('UPDATE ai_image_jobs SET result_url=NULL WHERE id=%s', (row['id'],))
    return len(rows)
