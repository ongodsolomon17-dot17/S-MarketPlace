"""Settings for the STECH MART API.

Every secret and deployment-specific value comes from an environment variable
(set in the Render dashboard), never from the code. See `.env.example`.
"""
import os
from cryptography.fernet import Fernet
from decimal import Decimal

# ----------------------------------------------------------------- run mode
# FLASK_DEBUG=1 relaxes the strict start-up checks below. Use it on your own computer only.
DEBUG = os.environ.get('FLASK_DEBUG') == '1'

# ----------------------------------------------------------------- database (Neon)
DATABASE_URL = os.environ.get('DATABASE_URL')
DB_SSLMODE = os.environ.get('DB_SSLMODE', 'require')   # Neon requires SSL; local testing sets "disable"

# ----------------------------------------------------------------- payments (Paystack)
# Payment providers. Provider 1 is Paystack (the old PAYSTACK_SECRET_KEY still works). To add another, set on Render:
#   PAYMENT_PROVIDER_2=stripe   PAYMENT_PROVIDER_2_SECRET_KEY=...   PAYMENT_PROVIDER_2_PUBLIC_KEY=...   PAYMENT_PROVIDER_2_WEBHOOK_SECRET=...
#   (Adyen also takes PAYMENT_PROVIDER_3_MERCHANT=...). Up to 9 slots. Then pick which countries use it in Admin > Payments.
def _provider_slots():
    found = {}
    for slot in range(1, 10):
        name = os.environ.get(f'PAYMENT_PROVIDER_{slot}', '').strip().lower()
        if not name:
            continue
        get = lambda suffix: os.environ.get(f'PAYMENT_PROVIDER_{slot}_{suffix}', '').strip()
        found[name] = {'slot': slot, 'secret_key': get('SECRET_KEY'), 'public_key': get('PUBLIC_KEY'), 'webhook_secret': get('WEBHOOK_SECRET'),
                       'merchant': get('MERCHANT'), 'base_url': get('BASE_URL')}
    return found


PAYMENT_PROVIDERS = _provider_slots()
PAYSTACK_SECRET_KEY = os.environ.get('PAYSTACK_SECRET_KEY', '') or PAYMENT_PROVIDERS.get('paystack', {}).get('secret_key', '')
if PAYSTACK_SECRET_KEY and 'paystack' not in PAYMENT_PROVIDERS:
    PAYMENT_PROVIDERS['paystack'] = {'slot': 1, 'secret_key': PAYSTACK_SECRET_KEY, 'public_key': '', 'webhook_secret': '', 'merchant': '', 'base_url': ''}
LOW_STOCK_HOLD_MINUTES = int(os.environ.get('LOW_STOCK_HOLD_MINUTES', '15'))   # shorter hold when an item is nearly sold out
LOW_STOCK_LIMIT = int(os.environ.get('LOW_STOCK_LIMIT', '5'))
ORDER_HOLD_MINUTES = int(os.environ.get('ORDER_HOLD_MINUTES', '30'))   # how long an unpaid order keeps its stock

#----------------------------------------------------------------- email (Resend)-----------------
# LOCAL_DEV=1 relaxes two rules for hand-coding on YOUR computer only: the compulsory admin two-step login, and email
# (codes are printed in the terminal instead of being emailed). It is ignored on Render (Render always sets RENDER) and
# ignored for any request that does not come from localhost, so it cannot weaken the live site even if set by mistake.
LOCAL_DEV = os.environ.get('LOCAL_DEV') == '1' and not os.environ.get('RENDER')


def local_dev_active():
    from flask import has_request_context, request
    return bool(LOCAL_DEV and has_request_context() and request.remote_addr in ('127.0.0.1', '::1')
                and request.host.split(':')[0] in ('localhost', '127.0.0.1'))


RESEND_API_KEY = os.environ.get('RESEND_API_KEY', '')
RESEND_FROM_EMAIL = os.environ.get('RESEND_FROM_EMAIL', '')
# ----------------------------------------------------------------- escrow and payouts
# The share of each sale that STECH MART keeps. 0 = no commission. Fixed at the moment a payment is received.
COMMISSION_PERCENT = Decimal(os.environ.get('COMMISSION_PERCENT', '0'))
if not Decimal('0') <= COMMISSION_PERCENT <= Decimal('50'):
    raise RuntimeError('COMMISSION_PERCENT must be between 0 and 50.')
# If a buyer never confirms delivery, release the money N days after the trader marks the item Delivered.
# 0 (the default) switches this off: money is then released only by the buyer's confirmation or by the admin.
AUTO_RELEASE_DAYS = int(os.environ.get('AUTO_RELEASE_DAYS', '7'))   # days after Delivered before the money is released (0 = never)
DISPUTE_WINDOW_DAYS = int(os.environ.get('DISPUTE_WINDOW_DAYS', '5'))   # buyer can report a problem this many days after Delivered (0 = no limit)
AUTO_RELEASE_WARN_DAYS = int(os.environ.get('AUTO_RELEASE_WARN_DAYS', '5'))
# Automatic-payout safety limits used until the super admin or a country admin saves their own for a country.
# They are naira amounts, so they apply to Nigeria only: any other country must have its limits set (in its own money) or every payout there waits for an admin.
PAYOUT_LIMIT_DEFAULTS = {'per_payout_unverified': Decimal('100000'), 'per_payout_verified': Decimal('100000'),
                         'daily_unverified': Decimal('300000'), 'daily_verified': Decimal('1000000')}
# Master switch for sending real transfers. Set AUTO_PAYOUT_ENABLED=1 on Render to allow it at all; each country also has its own switch.
AUTO_PAYOUT_ENABLED = os.environ.get('AUTO_PAYOUT_ENABLED', '') == '1'
AUTO_PAYOUT_MIN_ACCOUNT_AGE_HOURS = 72     # a bank account changed more recently than this always waits for an admin
AUTO_PAYOUT_NEW_TRADER_DAYS = 14           # unverified traders need an account this old ...
AUTO_PAYOUT_NEW_TRADER_ORDERS = 5          # ... and this many completed sales before payouts can be automatic
MIN_PAYOUT = Decimal(os.environ.get('MIN_PAYOUT', '1000'))       # the smallest payout a trader can request (naira)
# The admin (you) is identified by account id, NOT by email, because anyone can type any email at sign-up.
ADMIN_USER_IDS = {int(x) for x in os.environ.get('ADMIN_USER_IDS', '').split(',') if x.strip().isdigit()}

# ----------------------------------------------------------------- login tokens
TOKEN_MAX_AGE = 60 * 60 * 24 * 14   # a login lasts 14 days

# Encrypts authenticator-app secrets stored in the database.
MFA_ENCRYPTION_KEY = os.environ.get('MFA_ENCRYPTION_KEY', '')
if MFA_ENCRYPTION_KEY:
    try:
        Fernet(MFA_ENCRYPTION_KEY.encode())
    except (TypeError, ValueError) as error:
        raise RuntimeError('MFA_ENCRYPTION_KEY must be a valid Fernet key.') from error
elif not DEBUG:
    raise RuntimeError('MFA_ENCRYPTION_KEY must be set in production.')

SECRET_KEY = os.environ.get('SECRET_KEY', '')
if len(SECRET_KEY) < 32:
    if DEBUG:
        SECRET_KEY = SECRET_KEY or 'local-development-only-secret-do-not-deploy'
    else:
        # Refuse to start rather than run with a guessable key that would let anyone forge logins.
        raise RuntimeError('SECRET_KEY must be set to a random string of at least 32 characters.')

# A server-only secret mixed into trader PINs, so a stolen database alone cannot be used to guess 4-digit PINs offline.
# Set PIN_PEPPER on Render to its own random string (changing it later makes every saved PIN stop working).
PIN_PEPPER = os.environ.get('PIN_PEPPER', '') or SECRET_KEY

# Optional: only allow trader chat links on these websites (comma separated, e.g. wa.me,t.me). Empty = any public https site.
CHAT_ALLOWED_HOSTS = [h.strip().lower() for h in os.environ.get('CHAT_ALLOWED_HOSTS', '').split(',') if h.strip()]

# --------------------------------------------------------------------------- SMS phone verification
# Choose the company with SMS_PROVIDER: twilio, twilio_verify, vonage, termii, africastalking or infobip (more can be added in sms_service.py).
# All keys live ONLY here on Render, never in the website code. A chosen provider without its keys is OFF and never falls back to another company.
#   SMS_ACCOUNT      twilio / twilio_verify: Account SID      africastalking: username
#   SMS_API_KEY      vonage: API key   termii / africastalking / infobip: API key
#   SMS_API_SECRET   twilio / twilio_verify: Auth Token       vonage: API secret
#   SMS_SENDER       the sender name or number (twilio: From number or Messaging Service SID "MG...")
#   SMS_SERVICE_ID   twilio_verify only: the Verify Service SID ("VA...")
#   SMS_BASE_URL     infobip: your https base URL; termii / africastalking: optional https override
#   SMS_DAILY_LIMIT  most texts the whole platform may send per day (default 500): stops "SMS pumping" bills
#   SMS_VERIFY_REQUIRED  1 (default) = a verified phone is needed before a first order and before payouts, when SMS is on
SMS_PROVIDER = os.environ.get('SMS_PROVIDER', '').strip().lower()
SMS_ACCOUNT = os.environ.get('SMS_ACCOUNT', '').strip()
SMS_API_KEY = os.environ.get('SMS_API_KEY', '').strip()
SMS_API_SECRET = os.environ.get('SMS_API_SECRET', '').strip()
SMS_SENDER = os.environ.get('SMS_SENDER', '').strip()
SMS_SERVICE_ID = os.environ.get('SMS_SERVICE_ID', '').strip()
SMS_BASE_URL = os.environ.get('SMS_BASE_URL', '').strip().rstrip('/')
SMS_DAILY_LIMIT = int(os.environ.get('SMS_DAILY_LIMIT', '500') or 500)
SMS_VERIFY_REQUIRED = os.environ.get('SMS_VERIFY_REQUIRED', '1') != '0'

# --------------------------------------------------------------------------- built-in chat
# AI features (assistant, translation, smart replies). Choose the company with AI_PROVIDER: anthropic, openai or gemini.
#   anthropic: ANTHROPIC_API_KEY            openai: OPENAI_API_KEY (+ OPENAI_BASE_URL for Groq, OpenRouter, Together... any OpenAI-compatible service)
#   gemini:    GEMINI_API_KEY               CHAT_AI_MODEL (optional) picks the model, otherwise a cheap default for that company is used.
# Leave AI_PROVIDER empty and it uses Anthropic when ANTHROPIC_API_KEY is set. A chosen provider without its key is OFF; it never falls back to another company.
ANTHROPIC_API_KEY = os.environ.get('ANTHROPIC_API_KEY', '')
OPENAI_API_KEY = os.environ.get('OPENAI_API_KEY', '')
OPENAI_BASE_URL = os.environ.get('OPENAI_BASE_URL', 'https://api.openai.com/v1').rstrip('/')
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
AI_PROVIDER = os.environ.get('AI_PROVIDER', '').strip().lower() or ('anthropic' if ANTHROPIC_API_KEY else '')
AI_DEFAULT_MODELS = {'anthropic': 'claude-haiku-5-5', 'openai': 'gpt-4o-mini', 'gemini': 'gemini-2.0-flash'}
CHAT_AI_MODEL = os.environ.get('CHAT_AI_MODEL', '').strip() or AI_DEFAULT_MODELS.get(AI_PROVIDER, '')
# WebRTC servers for voice/video calls, as JSON, e.g. [{"urls":"stun:stun.l.google.com:19302"},{"urls":"turn:turn.example.com:3478","username":"u","credential":"p"}]
# A TURN server is needed for calls to work on every network; the free Google STUN default works on many.
import json as _json
try:
    CHAT_ICE_SERVERS = _json.loads(os.environ.get('CHAT_ICE_SERVERS', '')) or [{'urls': 'stun:stun.l.google.com:19302'}]
except ValueError:
    CHAT_ICE_SERVERS = [{'urls': 'stun:stun.l.google.com:19302'}]

# ----------------------------------------------------------------- delivery and maps
# MAPS_PROVIDER picks who answers address searches and pins: tomtom (default), mapbox or google. Switching is only this variable.
MAPS_PROVIDER = os.environ.get('MAPS_PROVIDER', 'tomtom').strip().lower()
# SERVER keys are secret: only this API uses them. BROWSER keys are public by design (they are inside the page that draws the map),
# so create them separately and restrict them to your website address in the provider's dashboard.
TOMTOM_API_KEY = os.environ.get('TOMTOM_API_KEY', '')
TOMTOM_BROWSER_KEY = os.environ.get('TOMTOM_BROWSER_KEY', '')
MAPBOX_SERVER_TOKEN = os.environ.get('MAPBOX_SERVER_TOKEN', '')       # a secret token (sk.) or a default public token (pk.)
MAPBOX_BROWSER_TOKEN = os.environ.get('MAPBOX_BROWSER_TOKEN', '')     # a public token (pk.) restricted to your website URL
GOOGLE_MAPS_SERVER_KEY = os.environ.get('GOOGLE_MAPS_SERVER_KEY', '')
GOOGLE_MAPS_BROWSER_KEY = os.environ.get('GOOGLE_MAPS_BROWSER_KEY', '')
# Which engine prices delivery. The page never chooses; only this server setting does.
DELIVERY_PRICING_ENGINE = os.environ.get('DELIVERY_PRICING_ENGINE', 'local').strip().lower()      # local | platform
DELIVERY_LOCAL_FALLBACK = os.environ.get('DELIVERY_LOCAL_FALLBACK', '0') == '1'                    # use local pricing if the platform engine is down (off by default)
PLATFORM_PRICING_API_URL = os.environ.get('PLATFORM_PRICING_API_URL', '')
PLATFORM_PRICING_API_KEY = os.environ.get('PLATFORM_PRICING_API_KEY', '')
# Only when road routing is unavailable: estimate distance as straight line x factor. Off by default, and always marked on the quote.
DELIVERY_ALLOW_STRAIGHT_LINE = os.environ.get('DELIVERY_ALLOW_STRAIGHT_LINE', '0') == '1'
DELIVERY_STRAIGHT_LINE_FACTOR = float(os.environ.get('DELIVERY_STRAIGHT_LINE_FACTOR', '1.4'))
DELIVERY_COUNTRY = os.environ.get('DELIVERY_COUNTRY', 'ng').lower()           # two-letter code that limits searches and pins to one country

# ----------------------------------------------------------------- CORS (which website may call this API)
ORIGINS = [o.strip().rstrip('/') for o in os.environ.get('FRONTEND_ORIGIN', '').split(',') if o.strip()]
if not ORIGINS:
    if DEBUG:
        ORIGINS = ['http://localhost:8000', 'http://127.0.0.1:8000']
    else:
        raise RuntimeError('FRONTEND_ORIGIN must be set to your Vercel site URL, e.g. https://your-site.vercel.app')
if '*' in ORIGINS and not DEBUG:
    raise RuntimeError('FRONTEND_ORIGIN must list exact site URLs, not *.')

# Paystack sends the buyer back to this address after paying; it appends ?reference=...
PAYMENT_RETURN_URL = ORIGINS[0] + '/'

# ----------------------------------------------------------------- shared constants
ROLES = {'buyer', 'trader'}
ORDER_REF_PATTERN = r'^SMP-(\d+)-[0-9a-f]{12}$'   # payment references look like SMP-<order id>-<random>

# Categories every new marketplace starts with. Traders can still type a new one when theirs is missing.
DEFAULT_CATEGORIES = [
    'Fashion & Clothing', 'Shoes & Bags', 'Jewelry & Accessories', 'Phones & Tablets',
    'Electronics & Gadgets', 'Computers & Accessories', 'Beauty & Personal Care',
    'Perfumes & Fragrances', 'Home & Kitchen', 'Furniture & Decor', 'Groceries & Food',
    'Health & Wellness', 'Baby & Kids', 'Sports & Fitness', 'Books & Stationery',
    'Art & Crafts', 'Automotive & Parts', 'Gifts & Occasions', 'General',
]

# ----------------------------------------------------------------- Cloudflare (all OFF until you set these on Render)
# Turnstile = the "are you human?" check on sign up / log in / forgot password. Both keys come from the Cloudflare dashboard.
# The site key is public (it is shown in the page); the secret key stays on Render only. Leave both empty = check is off.
TURNSTILE_SITE_KEY = os.environ.get('TURNSTILE_SITE_KEY', '').strip()
TURNSTILE_SECRET_KEY = os.environ.get('TURNSTILE_SECRET_KEY', '').strip()
TURNSTILE_ENABLED = bool(TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY)
# Set to 1 ONLY after the API address really goes through Cloudflare. Then the visitor's real address is read from the
# CF-Connecting-IP header, and only when the request truly came from a Cloudflare server (so nobody can fake it).
TRUST_CLOUDFLARE = os.environ.get('TRUST_CLOUDFLARE', '') == '1'
CLOUDFLARE_EXTRA_RANGES = [r.strip() for r in os.environ.get('CLOUDFLARE_EXTRA_RANGES', '').split(',') if r.strip()]

# ----------------------------------------------------------------- Sign in with Google (OFF until GOOGLE_CLIENT_ID is set)
GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID', '').strip()

# ----------------------------------------------------------------- staff (admins with roles and countries)
# SUPER_ADMIN = the one account that controls everything (a user id, e.g. 1 or ID1). ADMIN_USER_IDS keeps working for older admins.
_super_text = ''.join(ch for ch in os.environ.get('SUPER_ADMIN', '') if ch.isdigit())
SUPER_ADMIN_ID = int(_super_text) if _super_text else (min(ADMIN_USER_IDS) if ADMIN_USER_IDS else None)
ADMIN_IDLE_MINUTES = int(os.environ.get('ADMIN_IDLE_MINUTES', '30'))
INVITE_BASE_URL = (os.environ.get('INVITE_BASE_URL') or (ORIGINS[0] if ORIGINS else '')).rstrip('/')
