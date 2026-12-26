"""Stech AI image studio: settings, per-trader edit tokens and the image providers.

Rules
- The whole service and each tool are OFF until an admin switches them on, and a tool also needs a connected provider.
- Providers are chosen on Render, never in the frontend:
    AI_IMAGE_PROVIDER=openai                  the provider used for every tool
    AI_IMAGE_PROVIDER_REBRAND=gemini          (optional) a different provider for one tool: REBRAND, UPSCALE, BACKGROUND, EFFECTS
    AI_IMAGE_KEY_OPENAI=...  AI_IMAGE_KEY_GEMINI=...      one key per provider
    AI_IMAGE_MODEL_OPENAI=...                 (optional) model name override
  Adapters: openai, gemini, stability, replicate, photoroom, claid, cloudinary (uses the shop's own Cloudinary account, no extra key). Each lists the tools it can do (ADAPTER_TOOLS); a tool whose
  provider cannot do it is OFF. Replicate needs a model: AI_IMAGE_MODEL_REPLICATE (and optionally ..._REPLICATE_UPSCALE etc.).
  A provider without its key is OFF for the tools that use it, and a tool NEVER falls back to a different company.
- Tokens: every trader has a number of AI edits (admin sets it; subscribed traders get a bigger number). It is per trader,
  not per product. Raised in ONE atomic statement so parallel requests cannot take the last token twice.
  A failure on the provider's side gives the token back. `bonus` is where tokens earned later (e.g. by watching an ad) are added.
- Pictures stay on Cloudinary. The trader's original is never replaced; a result becomes the main photo only when they tap Use.
"""
import base64
import json
import os
import re
import time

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
    if not (name and name in ADAPTERS and tool in ADAPTER_TOOLS.get(name, ())):
        return False
    if name == 'cloudinary':                   # uses the Cloudinary account the shop already has: no separate key
        import image_service
        return bool(image_service.cloudinary_ready())
    return bool(_key(name))


def provider_summary():
    return {t: {'provider': provider_for(t) or None, 'ready': tool_ready(t),
                'unsupported': bool(provider_for(t) in ADAPTERS and t not in ADAPTER_TOOLS.get(provider_for(t), ()))} for t in TOOLS}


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


def _stability(job, image, mime, key):
    """Stable Image "Structure": redraws the picture from the prompt while keeping its layout, so the product stays where it is."""
    response = requests.post('https://api.stability.ai/v2beta/stable-image/control/structure',
                             headers={'Authorization': f'Bearer {key}', 'Accept': 'image/*'},
                             data={'prompt': job['full_prompt'], 'control_strength': '0.8', 'output_format': 'jpeg'},
                             files={'image': ('photo.jpg', image, mime)}, timeout=TIMEOUT)
    if response.status_code != 200 or not response.content:
        raise ProviderFailed(f'stability {response.status_code}')
    return response.content, 'image/jpeg'


def _photoroom(job, image, mime, key):
    """Photoroom Image Editing API v2: a new AI background plus soft AI shadow and relight."""
    fields = {'background.prompt': job['full_prompt'][:400], 'shadow.mode': 'ai.soft', 'padding': '0.1', 'outputSize': '1600x1600'}
    if job['tool'] in ('rebrand', 'effects'):
        fields['lighting.mode'] = 'ai.auto'
    response = requests.post('https://image-api.photoroom.com/v2/edit', headers={'x-api-key': key, 'Accept': 'image/*'},
                             data=fields, files={'imageFile': ('photo.jpg', image, mime)}, timeout=TIMEOUT)
    if response.status_code != 200 or not response.content:
        raise ProviderFailed(f'photoroom {response.status_code}')
    return response.content, response.headers.get('Content-Type', 'image/png').split(';')[0]


def _claid(job, image, mime, key):
    """Claid.ai: upscaling and polishing. The result is fetched from the temporary address Claid returns."""
    spec = {'operations': {'restorations': {'upscale': 'smart_enhance', 'polish': True}, 'resizing': {'width': '200%', 'height': '200%'}},
            'output': {'format': {'type': 'jpeg', 'quality': 92}}}
    response = requests.post('https://api.claid.ai/v1/image/edit/upload', headers={'Authorization': f'Bearer {key}'},
                             files={'file': ('photo', image, mime), 'data': (None, json.dumps(spec), 'application/json')}, timeout=TIMEOUT)
    if response.status_code != 200:
        raise ProviderFailed(f'claid {response.status_code}')
    url = (((response.json().get('data') or {}).get('output')) or {}).get('tmp_url')
    return _download(url, ('claid.ai', 'claid-ai.s3.amazonaws.com', 'storage.googleapis.com'))


_REPLICATE_DEFAULT = {'upscale': 'nightmareai/real-esrgan'}


def _replicate(job, image, mime, key):
    """Replicate: runs the model named in AI_IMAGE_MODEL_REPLICATE (default: Flux Kontext Pro; Real-ESRGAN for upscale)."""
    tool = job['tool']
    model = (os.environ.get(f'AI_IMAGE_MODEL_REPLICATE_{tool.upper()}') or os.environ.get('AI_IMAGE_MODEL_REPLICATE')
             or _REPLICATE_DEFAULT.get(tool) or 'black-forest-labs/flux-kontext-pro').strip().strip('/')
    if not re.fullmatch(r'[\w.-]+/[\w.-]+', model):
        raise ProviderFailed('replicate model name is not valid')
    data_url = f'data:{mime};base64,' + base64.b64encode(image).decode()
    if 'esrgan' in model or 'upscale' in model:
        payload = {'image': data_url, 'scale': 2}
    elif 'kontext' in model:
        payload = {'prompt': job['full_prompt'], 'input_image': data_url, 'output_format': 'jpg'}
    else:
        payload = {'prompt': job['full_prompt'], 'image': data_url}
    headers = {'Authorization': f'Bearer {key}', 'Prefer': 'wait=60'}
    response = requests.post(f'https://api.replicate.com/v1/models/{model}/predictions', headers=headers, json={'input': payload}, timeout=TIMEOUT)
    if response.status_code not in (200, 201):
        raise ProviderFailed(f'replicate {response.status_code}')
    prediction, waited = response.json(), 0
    while prediction.get('status') in ('starting', 'processing') and waited < 40:      # Prefer: wait gives up after 60s; poll a little longer
        time.sleep(2); waited += 2
        poll = requests.get(prediction['urls']['get'], headers={'Authorization': f'Bearer {key}'}, timeout=30)
        if poll.status_code != 200:
            raise ProviderFailed(f'replicate poll {poll.status_code}')
        prediction = poll.json()
    if prediction.get('status') != 'succeeded':
        raise ProviderFailed('replicate did not finish')
    output = prediction.get('output')
    url = output[0] if isinstance(output, list) and output else output
    return _download(url, ('replicate.delivery',), bearer=key)


def _cloudinary(job, image, mime, key):
    """Cloudinary AI, on your existing Cloudinary account (no extra key). The photo is stored privately for a moment, the AI
    transformation is applied through a signed address, the result is read back, and the private copy is deleted."""
    import io
    import cloudinary
    import cloudinary.uploader
    import cloudinary.utils
    from urllib.parse import quote
    tool = job['tool']
    wish = re.sub(r"[^\w\s.'-]", ' ', job.get('prompt') or '')
    wish = ' '.join(wish.split())[:120]
    background = quote(wish or 'clean professional studio background with soft light', safe='')
    steps = {
        'upscale': [{'effect': 'upscale'}, {'width': 2400, 'height': 2400, 'crop': 'limit'}],
        'background': [{'effect': f'gen_background_replace:prompt_{background}'}],
        'rebrand': [{'effect': f'gen_background_replace:prompt_{background}'}, {'effect': 'enhance'}],
        'effects': [{'effect': 'enhance'}, {'effect': 'improve'}],
    }[tool]
    if tool == 'upscale':                      # Cloudinary only accepts under 4.2 MP and makes it 4x bigger: start from a modest size
        from PIL import Image
        small = Image.open(io.BytesIO(image)); small.thumbnail((1024, 1024)); buffer = io.BytesIO(); small.save(buffer, 'JPEG', quality=92); image = buffer.getvalue()
    upload = cloudinary.uploader.upload(io.BytesIO(image), folder='s-market-place-ai-temp', resource_type='image', type='authenticated')
    public_id = upload['public_id']
    try:
        url, _ = cloudinary.utils.cloudinary_url(public_id, type='authenticated', sign_url=True, secure=True, transformation=steps, format='jpg')
        host = (url.split('/')[2] if '//' in url else '')
        if host != 'res.cloudinary.com' and not host.endswith('.cloudinary.com'):
            raise ProviderFailed('unexpected cloudinary address')
        for _ in range(20):                    # generative pictures are made on first request: 420/423 mean "not ready yet"
            response = requests.get(url, timeout=60)
            if response.status_code in (420, 423):
                time.sleep(2)
                continue
            if response.status_code != 200 or not response.content:
                raise ProviderFailed(f'cloudinary {response.status_code}')
            return response.content, response.headers.get('Content-Type', 'image/jpeg').split(';')[0]
        raise ProviderFailed('cloudinary took too long')
    finally:
        try:
            cloudinary.uploader.destroy(public_id, type='authenticated', invalidate=True)
        except Exception:      # noqa: BLE001  the private copy is also tagged for the weekly clean-up by Cloudinary folder rules
            pass


def _download(url, hosts, bearer=None):
    """Fetch a provider's result picture. Only https, only the provider's own hosts, size capped (nothing else is ever fetched)."""
    from urllib.parse import urlparse
    parsed = urlparse(url or '')
    host = (parsed.hostname or '').lower()
    if parsed.scheme != 'https' or not any(host == h or host.endswith('.' + h) for h in hosts):
        raise ProviderFailed('the provider returned an unexpected address')
    response = requests.get(url, headers={'Authorization': f'Bearer {bearer}'} if bearer else {}, timeout=60, stream=True)
    if response.status_code != 200:
        raise ProviderFailed(f'download {response.status_code}')
    data = b''
    for chunk in response.iter_content(65536):
        data += chunk
        if len(data) > 12 * 1024 * 1024:
            break
    if not data or len(data) > 12 * 1024 * 1024:
        raise ProviderFailed('the result picture is empty or too large')
    return data, response.headers.get('Content-Type', 'image/jpeg').split(';')[0]


# name -> callable(job, image_bytes, mime, key) -> (bytes, mime). Add another company here, then name it in AI_IMAGE_PROVIDER.
ADAPTERS = {'openai': _openai, 'gemini': _gemini, 'stability': _stability, 'replicate': _replicate, 'photoroom': _photoroom, 'claid': _claid,
            'cloudinary': _cloudinary}
# what each company can do here; a tool whose provider cannot do it stays "coming soon"
ADAPTER_TOOLS = {'openai': TOOLS, 'gemini': TOOLS, 'replicate': TOOLS, 'cloudinary': TOOLS,
                 'stability': ('rebrand', 'background', 'effects'), 'photoroom': ('rebrand', 'background', 'effects'), 'claid': ('upscale',)}


def run(tool, job, image, mime):
    name = provider_for(tool)
    if not tool_ready(tool):
        raise NotConnected(tool)
    job = dict(job, tool=tool, full_prompt=build_prompt(tool, job.get('preset'), job.get('prompt')))
    return ADAPTERS[name](job, image, mime, _key(name) if name != 'cloudinary' else '')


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


RESET_HOURS = 24


def _reset_if_due(con, trader_id):
    """Tokens come back 24 hours after the last one was used up (earned bonus tokens are spent by then, so they reset too)."""
    con.execute("UPDATE ai_image_tokens SET used=0, bonus=0, exhausted_at=NULL WHERE trader_id=%s AND exhausted_at IS NOT NULL AND exhausted_at <= NOW() - make_interval(hours => %s)",
                (trader_id, RESET_HOURS))


def allowance(con, trader_id, settings):
    _reset_if_due(con, trader_id)
    row = con.execute('SELECT used, bonus, exhausted_at FROM ai_image_tokens WHERE trader_id=%s', (trader_id,)).fetchone()
    subscriber = is_subscriber(con, trader_id)
    base = settings['max_tries_subscribed'] if subscriber else settings['max_tries']
    used, bonus = (row['used'], row['bonus']) if row else (0, 0)
    remaining = max(0, base + bonus - used)
    resets_in = None
    if remaining == 0 and row:
        if row['exhausted_at'] is None:      # e.g. the admin lowered the limit: the 24 hours start now
            con.execute('UPDATE ai_image_tokens SET exhausted_at=NOW() WHERE trader_id=%s AND exhausted_at IS NULL', (trader_id,))
            resets_in = RESET_HOURS * 3600
        else:
            resets_in = int(con.execute("SELECT GREATEST(0, EXTRACT(EPOCH FROM (exhausted_at + make_interval(hours => %s) - NOW())))::int AS s FROM ai_image_tokens WHERE trader_id=%s",
                                        (RESET_HOURS, trader_id)).fetchone()['s'])
    return {'base': base, 'total': base + bonus, 'used': used, 'remaining': remaining, 'subscriber': subscriber, 'resets_in': resets_in}


def take_token(con, trader_id, base):
    """Use one token. True when there was one left. A single statement, so the limit cannot be beaten by parallel requests.
    Using the last one starts the 24 hour clock."""
    con.execute('INSERT INTO ai_image_tokens(trader_id) VALUES (%s) ON CONFLICT DO NOTHING', (trader_id,))
    _reset_if_due(con, trader_id)
    row = con.execute('UPDATE ai_image_tokens SET used = used + 1, exhausted_at = CASE WHEN used + 1 >= %s + bonus THEN NOW() ELSE exhausted_at END '
                      'WHERE trader_id=%s AND used < %s + bonus RETURNING used', (base, trader_id, base)).fetchone()
    return row is not None


def give_back_token(con, trader_id):
    con.execute('UPDATE ai_image_tokens SET used = GREATEST(0, used - 1), exhausted_at=NULL WHERE trader_id=%s', (trader_id,))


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
