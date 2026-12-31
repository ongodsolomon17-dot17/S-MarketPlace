"""Accounts: sign up, log in, profile settings, password change and image upload."""
import os
import re
import hashlib
import secrets
import payment_providers
import payment_service
from hashtags import SHOP_TAG_LIMIT, clean_hashtags
import subscription_service
import cloudinary.uploader
import psycopg
from flask import Blueprint, current_app, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

import config
import countries
import staff_service
from cloudflare import check_turnstile
import email_service
import escrow_service
import image_service
import security_service as sec
from routes.security import start_email_change
from auth import (
    USER_COLUMNS,
    current_user,
    make_admin_mfa_challenge,
    revoke_all_sessions,
    make_token,
    public_user,
    require_login,
    require_role,
    read_admin_mfa_challenge
)
from itsdangerous import BadSignature, SignatureExpired
import mfa_service
from database import db
from routes.trader_tools import check_pin
from helpers import (TOO_MANY_MESSAGE, iso, json_body, too_many_requests)

bp = Blueprint('accounts', __name__)
EMAIL_PATTERN = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
BIO_MAX = 120


def _too_many():
    return jsonify(error=TOO_MANY_MESSAGE), 429


# ----------------------------------------------------------------------------- sign up / log in
@bp.post('/api/register')
def register():
    """Create a buyer or trader account and sign the new user in."""
    if too_many_requests('register', 8, 600):
        return _too_many()
    data = json_body()
    human = check_turnstile(data, request.remote_addr)
    if human:
        return jsonify(error=human[0], captcha=True), human[1]
    role = str(data.get('role', '')).lower()
    first, last = str(data.get('first_name', '')).strip(), str(data.get('last_name', '')).strip()
    username, email = str(data.get('username', '')).strip(), str(data.get('email', '')).strip().lower()
    phone, password = str(data.get('phone', '')).strip(), str(data.get('password', ''))
    store = str(data.get('store_name', '')).strip() if role == 'trader' else ''
    country = countries.valid_code(data.get('country')) or countries.DEFAULT_COUNTRY

    if role not in config.ROLES:
        return jsonify(error='Choose a buyer or trader account.'), 400
    if not all([first, last, username, email, password]):
        return jsonify(error='Please complete all required fields.'), 400
    if len(first) > 80 or len(last) > 80 or len(phone) > 40 or len(store) > 120 or len(email) > 255:
        return jsonify(error='One of the fields is too long.'), 400
    if not EMAIL_PATTERN.match(email):
        return jsonify(error='Enter a valid email address.'), 400
    if not 3 <= len(username) <= 30 or not re.fullmatch(r'[A-Za-z0-9_.-]+', username):
        return jsonify(error='Username must be 3–30 characters and use letters, numbers, dots, underscores or hyphens.'), 400
    if not 8 <= len(password) <= 128:
        return jsonify(error='Password must be between 8 and 128 characters.'), 400
    if role == 'trader' and not store:
        return jsonify(error='Enter your shop name to create a trader account.'), 400

    password_hash = generate_password_hash(password)
    try:
        with db() as con:
            country_row = countries.country_row(con, country)
            if not country_row or not country_row['launched']:
                return jsonify(error='That country is not open on STECH MART yet.'), 400
            if 'phone_national' in data:                       # new sign-up form: country code + number
                phone, phone_error = countries.normalise_phone(country_row, data.get('phone_national'))
                if phone_error:
                    return jsonify(error=phone_error), 400
            row = con.execute(
                f'INSERT INTO users(role,first_name,last_name,username,email,phone,password_hash,store_name,country) '
                f'VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING {USER_COLUMNS}',
                (role, first, last, username, email, phone, password_hash, store, country)).fetchone()
            if role == 'trader':
                con.execute(
                    'INSERT INTO trader_subscriptions(trader_id) VALUES(%s) '
                    'ON CONFLICT (trader_id) DO NOTHING',
                    (row['id'],)
                )
            con.execute('UPDATE users SET onboarding_pending = TRUE WHERE id = %s', (row['id'],))
            sec.log_event(con, row['id'], 'login', 'account created')
            code = sec.new_code(con, row['id'], 'verify') if email_service.email_ready() else None
        if code:                                  # best effort: a missing email never blocks sign-up
            email_service.send_email(email, 'Verify your STECH MART email', f'Welcome to STECH MART! Your verification code is {code}. It works for {sec.CODE_MINUTES} minutes.')
        return jsonify(message=f'{role.title()} account created successfully.', user=public_user(row),
                       token=make_token(row['id'], password_hash))
    except psycopg.errors.UniqueViolation:
        return jsonify(error='That username or email is already registered. Try signing in instead.'), 409


@bp.post('/api/login')
def login():
    """Sign in with a username or email plus password."""
    if too_many_requests('login', 10, 300):
        return _too_many()

    data = json_body()
    human = check_turnstile(data, request.remote_addr)
    if human:
        return jsonify(error=human[0], captcha=True), human[1]
    identity = str(data.get('identity', '')).strip()
    password = str(data.get('password', ''))

    with db() as con:
        row = con.execute(
            'SELECT * FROM users WHERE LOWER(username)=LOWER(%s) OR LOWER(email)=LOWER(%s)',
            (identity, identity)
        ).fetchone()
        if row:
            wait = sec.lock_remaining(row)
            if wait:                                              # this ACCOUNT is locked, whatever device is trying
                return jsonify(error=f"Too many wrong passwords. For safety this account is locked for {wait} more minute{'' if wait == 1 else 's'}. "
                                     'You can also reset your password with "Forgot password?".', locked=True), 429
        if not row or not check_password_hash(row['password_hash'], password):
            if row:
                fails = row['failed_logins'] + 1
                if fails >= sec.LOGIN_FAILS_BEFORE_LOCK:
                    con.execute("UPDATE users SET failed_logins=0, locked_until=NOW() + make_interval(mins => %s) WHERE id=%s", (sec.LOCK_MINUTES, row['id']))
                    sec.log_event(con, row['id'], 'locked')
                    escrow_service.notify(con, row['id'], 'Your account was locked for a while',
                                          f'Someone entered a wrong password {sec.LOGIN_FAILS_BEFORE_LOCK} times. If it was not you, reset your password.', 'settings')
                else:
                    con.execute('UPDATE users SET failed_logins=%s WHERE id=%s', (fails, row['id']))
                    sec.log_event(con, row['id'], 'login_failed')
            return jsonify(error='Incorrect username/email or password.'), 401
        if row['failed_logins']:
            con.execute('UPDATE users SET failed_logins=0 WHERE id=%s', (row['id'],))

    if staff_service.is_admin_id(row['id']):
        with db() as con:
            mfa = con.execute(
                """SELECT enabled_at
                   FROM admin_mfa
                   WHERE admin_user_id=%s AND enabled_at IS NOT NULL""",
                (row['id'],)
            ).fetchone()

        if mfa:
            return jsonify(
                message='Enter the code from your authenticator app.',
                mfa_required=True,
                challenge=make_admin_mfa_challenge(row['id'], row['password_hash'])
            )

    with db() as con:
        has_mfa = con.execute('SELECT 1 FROM user_mfa WHERE user_id=%s AND enabled_at IS NOT NULL', (row['id'],)).fetchone()
    if has_mfa:                                                   # optional two-step sign-in turned on by the user
        from routes.account_security import start_mfa_challenge
        return jsonify(start_mfa_challenge(row))
    with db() as con:
        sec.note_login(con, row)
    return jsonify(
        message='You are now signed in.',
        user=public_user(row),
        token=make_token(row['id'], row['password_hash'])
    )

@bp.post('/api/admin/mfa/login')
def complete_admin_mfa_login():
    data = json_body()
    challenge = str(data.get('challenge', '')).strip()
    code = str(data.get('code', '')).strip()
    recovery_code = str(data.get('recovery_code', '')).strip().upper()

    if not challenge or (not code and not recovery_code):
        return jsonify(error='Enter an authenticator code or recovery code.'), 400

    if too_many_requests(f'admin-mfa-login:{challenge[:32]}', 10, 300):
        return _too_many()

    try:
        payload = read_admin_mfa_challenge(challenge)
    except (BadSignature, SignatureExpired, TypeError, ValueError):
        return jsonify(error='Your sign-in challenge expired. Sign in again.'), 401

    if not isinstance(payload, list) or len(payload) != 2:
        return jsonify(error='Your sign-in challenge is invalid. Sign in again.'), 401

    user_id = payload[0]
    if not isinstance(user_id, int) or not staff_service.is_admin_id(user_id):
        return jsonify(error='This sign-in challenge is invalid.'), 401

    with db() as con:
        row = con.execute(
            """SELECT u.password_hash, m.secret_encrypted, m.last_used_step
               FROM users u
               JOIN admin_mfa m ON m.admin_user_id = u.id
               WHERE u.id=%s AND m.enabled_at IS NOT NULL""",
            (user_id,)
        ).fetchone()

    if not row:
        return jsonify(error='Authenticator MFA is not enabled for this admin.'), 401

    if code:
        secret = mfa_service.decrypt_secret(row['secret_encrypted'])
        matched_step = mfa_service.matching_totp_step(secret, code)

        if matched_step is None:
            with db() as con:
                sec.log_event(con, user_id, 'admin_mfa_failed')
            return jsonify(error='That authenticator code is invalid or expired.'), 401

        with db() as con:
            accepted = con.execute(
                """UPDATE admin_mfa
                   SET last_used_step=%s, updated_at=NOW()
                   WHERE admin_user_id=%s
                     AND enabled_at IS NOT NULL
                     AND last_used_step < %s
                   RETURNING admin_user_id""",
                (matched_step, user_id, matched_step)
            ).fetchone()

        if not accepted:
            return jsonify(error='That code was already used. Enter the current code.'), 401

    else:
        if not re.fullmatch(r'[A-F0-9]{16}', recovery_code):
            return jsonify(error='That recovery code is invalid.'), 401

        recovery_hash = hashlib.sha256(recovery_code.encode('ascii')).hexdigest()

        with db() as con:
            consumed = con.execute(
                """UPDATE admin_mfa_recovery_codes
                   SET used_at=NOW()
                   WHERE admin_user_id=%s
                     AND code_hash=%s
                     AND used_at IS NULL
                   RETURNING id""",
                (user_id, recovery_hash)
            ).fetchone()

        if not consumed:
            return jsonify(error='That recovery code is invalid or has already been used.'), 401

    with db() as con:
        sec.log_event(con, user_id, 'admin_login')
        admin_row = con.execute(f'SELECT {USER_COLUMNS} FROM users WHERE id=%s', (user_id,)).fetchone()
    return jsonify(
        message='You are now signed in.',
        user=public_user(admin_row),
        token=make_token(user_id, row['password_hash'], admin_mfa_verified=True)
    )

@bp.post('/api/logout')
def logout():
    """Tokens live in the browser, so signing out is done there; this just confirms."""
    return jsonify(message='Signed out.')

@bp.get('/api/trader/subscription')
@require_role('trader')
def trader_subscription():
    with db() as con:
        terms = subscription_service.subscription_terms(con, g.user['id'])
        if not terms['charged']:
            far = iso(con.execute("SELECT NOW() + INTERVAL '10 years' AS t").fetchone()['t'])
            return jsonify(subscription=dict(status='active', plan='free', trial_starts_at=None, trial_ends_at=None, current_period_starts_at=None,
                                             current_period_ends_at=far, auto_renew=False, can_add_products=True),
                           plans={}, payments_enabled=False, has_ever_subscribed=False, free_period=True,
                           paid_starts_at=iso(terms['starts_at']) if terms['open'] and terms['starts_at'] else None)
        row = con.execute(
            """SELECT status, plan, trial_starts_at, trial_ends_at,
                      current_period_starts_at, current_period_ends_at, auto_renew,
                      (
                          (status = 'trial' AND trial_ends_at > NOW())
                          OR
                          (status = 'active' AND current_period_ends_at > NOW())
                      ) AS can_add_products
               FROM trader_subscriptions
               WHERE trader_id=%s
               FOR UPDATE""",
            (g.user['id'],)
        ).fetchone()

        plan_rows = con.execute(
            'SELECT plan, price_ngn FROM trader_subscription_plans ORDER BY plan'
        ).fetchall()
        payment_history = con.execute(
            """SELECT EXISTS(
                   SELECT 1 FROM trader_subscription_payments
                   WHERE trader_id=%s AND status='paid'
               ) AS has_ever_subscribed""",
            (g.user['id'],)
        ).fetchone()
        has_ever_subscribed = bool(payment_history['has_ever_subscribed'])

        if row and row['status'] in ('trial', 'active') and not row['can_add_products']:
            con.execute(
                """UPDATE trader_subscriptions
                   SET status='expired', updated_at=NOW()
                   WHERE trader_id=%s AND status IN ('trial', 'active')""",
                (g.user['id'],)
            )

    plans = {plan: float(amount) for plan, amount in terms['prices'].items()}

    if not row:
        return jsonify(
            subscription=None,
            plans=plans, currency=terms['currency'],
            payments_enabled=payment_providers.ready(terms['provider']),
            has_ever_subscribed=has_ever_subscribed
        )

    subscription = dict(row)

    if subscription['status'] in ('trial', 'active') and not subscription['can_add_products']:
        subscription['status'] = 'expired'

    for field in (
        'trial_starts_at',
        'trial_ends_at',
        'current_period_starts_at',
        'current_period_ends_at'
    ):
        subscription[field] = iso(subscription[field])

    return jsonify(
        subscription=subscription,
        plans=plans, currency=terms['currency'], can_auto_renew=terms['recurring'],
        payments_enabled=payment_providers.ready(terms['provider']),
        has_ever_subscribed=has_ever_subscribed
    )

@bp.post('/api/trader/subscription/checkout')
@require_role('trader')
def start_trader_subscription_checkout():
    if too_many_requests(f'subscription-checkout:{g.user["id"]}', 5, 300):
        return _too_many()

    data = json_body()
    plan = str(data.get('plan', '')).strip()
    auto_renew = data.get('auto_renew', False)

    if plan not in ('monthly', 'yearly'):
        return jsonify(error='Choose a monthly or yearly plan.'), 400

    if not isinstance(auto_renew, bool):
        return jsonify(error='Choose whether to turn on auto-renew.'), 400

    reference = f'SMP-SUB-{g.user["id"]}-{secrets.token_hex(10)}'

    with db() as con:
        subscription = con.execute(
            'SELECT trader_id FROM trader_subscriptions WHERE trader_id=%s FOR UPDATE',
            (g.user['id'],)
        ).fetchone()

        if not subscription:
            return jsonify(error='Your trader subscription record was not found.'), 404

        # The price, currency and provider come from the trader's own country on the server, never from the browser.
        terms = subscription_service.subscription_terms(con, g.user['id'])
        if not terms['charged']:
            return jsonify(error='Pro features are free in your country for now, so there is nothing to pay.'), 409
        provider, currency = terms['provider'], terms['currency']
        if not payment_providers.ready(provider):
            return jsonify(error='Subscription payments are not configured yet. Please contact the marketplace owner.'), 503
        if auto_renew and not terms['recurring']:
            return jsonify(error='Automatic renewal is not available in your country yet. Pay for one period instead.'), 400
        amount_minor = subscription_service.plan_amount_minor(terms, plan)
        legacy = terms['country'] == 'ng'
        if legacy:
            plan_row = con.execute('SELECT paystack_plan_code AS code FROM trader_subscription_plans WHERE plan=%s FOR UPDATE', (plan,)).fetchone()
        else:
            plan_row = con.execute('SELECT provider, provider_plan_code AS code FROM subscription_prices WHERE plan=%s AND country=%s FOR UPDATE',
                                   (plan, terms['country'])).fetchone()
        if not plan_row:
            return jsonify(error='That subscription plan is unavailable.'), 404

        plan_code = plan_row['code'] if legacy or plan_row['provider'] == provider else None   # a code made at another provider is never reused

        if auto_renew:
            try:
                plan_code = payment_service.paystack_sync_subscription_plan(plan, None, plan_code, currency=currency, amount_minor=amount_minor)
            except Exception:
                current_app.logger.exception('Could not sync the subscription plan with the provider.')
                return jsonify(error='Could not prepare this plan with the payment provider.'), 502
            if legacy:
                con.execute('UPDATE trader_subscription_plans SET paystack_plan_code=%s, updated_at=NOW() WHERE plan=%s', (plan_code, plan))
            else:
                con.execute('UPDATE subscription_prices SET provider_plan_code=%s, provider=%s, updated_at=NOW() WHERE plan=%s AND country=%s',
                            (plan_code, provider, plan, terms['country']))

        con.execute(
            """INSERT INTO trader_subscription_payments
                   (trader_id, plan, amount_ngn, amount_minor, currency, provider, auto_renew, reference, paystack_plan_code)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (g.user['id'], plan, amount_minor // 100 if currency == 'NGN' else None, amount_minor, currency, provider,
             auto_renew, reference, plan_code if auto_renew else None)
        )

    try:
        checkout_url = payment_service.paystack_initialize_trader_subscription(
            g.user['id'], reference, g.user['email'], None, plan_code if auto_renew else None,
            currency=currency, amount_minor=amount_minor
        )
    except Exception:
        current_app.logger.exception('Could not initialize trader subscription payment.')
        with db() as con:
            con.execute(
                """UPDATE trader_subscription_payments
                   SET status='failed', updated_at=NOW()
                   WHERE reference=%s AND status='pending'""",
                (reference,)
            )
        return jsonify(error='Could not start the subscription payment. Please try again.'), 502

    return jsonify(checkout_url=checkout_url, reference=reference)

@bp.post('/api/trader/subscription/verify')
@require_role('trader')
def verify_trader_subscription_payment():
    if too_many_requests(f'subscription-verify:{g.user["id"]}', 10, 300):
        return _too_many()

    data = json_body()
    reference = str(data.get('reference', '')).strip()

    expected_reference = rf'SMP-SUB-{g.user["id"]}-[a-f0-9]{{20}}'
    if not re.fullmatch(expected_reference, reference):
        return jsonify(error='That subscription payment reference is not valid.'), 400

    with db() as con:
        payment = con.execute(
            """SELECT status
               FROM trader_subscription_payments
               WHERE reference=%s AND trader_id=%s""",
            (reference, g.user['id'])
        ).fetchone()

    if not payment:
        return jsonify(error='Subscription payment not found.'), 404

    if payment['status'] == 'paid':
        return jsonify(paid=True, message='Your subscription payment is already confirmed.')

    if payment['status'] != 'pending':
        return jsonify(paid=False, message='This subscription payment is no longer pending.'), 409

    try:
        verified = payment_service.paystack_verify(reference)
    except Exception:
        current_app.logger.exception('Paystack subscription verification failed.')
        return jsonify(error='Could not reach Paystack to confirm payment. Try again shortly.'), 502

    if not verified or verified.get('status') != 'success':
        return jsonify(
            paid=False,
            message='Payment has not been confirmed yet. You can try checking again shortly.'
        )

    if verified.get('reference') != reference:
        return jsonify(error='Paystack returned a different payment reference.'), 409

    with db() as con:
        result = subscription_service.settle_trader_subscription_payment(
            con,
            reference,
            int(verified.get('amount', 0)),
            verified.get('currency'),
            verified.get('id')
        )

    if result in ('paid', 'already_paid'):
        return jsonify(paid=True, message='Payment confirmed. Your subscription is active.')

    if result == 'amount_mismatch':
        current_app.logger.error('Subscription payment amount or currency mismatch for %s.', reference)
        return jsonify(error='The payment amount could not be verified. Contact support.'), 409

    return jsonify(error='This subscription payment could not be settled.'), 409


@bp.post('/api/trader/subscription/auto-renew/disable')
@require_role('trader')
def disable_trader_subscription_auto_renew():
    if too_many_requests(f'subscription-auto-renew:{g.user["id"]}', 5, 300):
        return _too_many()

    with db() as con:
        subscription = con.execute(
            """SELECT auto_renew, paystack_subscription_code,
                      paystack_subscription_email_token_encrypted
               FROM trader_subscriptions
               WHERE trader_id=%s
               FOR UPDATE""",
            (g.user['id'],)
        ).fetchone()

    if not subscription:
        return jsonify(error='Your subscription record was not found.'), 404

    if not subscription['auto_renew']:
        return jsonify(message='Auto-renew is already off.')

    if (
        not subscription['paystack_subscription_code']
        or not subscription['paystack_subscription_email_token_encrypted']
    ):
        return jsonify(
            error='The recurring subscription details are not ready yet. Please try again shortly.'
        ), 409

    try:
        email_token = mfa_service.decrypt_secret(
            subscription['paystack_subscription_email_token_encrypted']
        )
        payment_service.paystack_disable_subscription(
            subscription['paystack_subscription_code'],
            email_token
        )
    except Exception:
        current_app.logger.exception('Could not disable Paystack subscription.')
        return jsonify(error='Could not turn off auto-renew with Paystack. Please try again.'), 502

    with db() as con:
        con.execute(
            """UPDATE trader_subscriptions
               SET auto_renew=FALSE, updated_at=NOW()
               WHERE trader_id=%s""",
            (g.user['id'],)
        )

    return jsonify(
        message='Auto-renew is off. Your current paid access remains until its end date.'
    )


@bp.get('/api/me')
def me():
    """Who am I? Returns the signed-in user, or null for guests."""
    return jsonify(user=current_user())


# ----------------------------------------------------------------------------- settings
@bp.patch('/api/profile/edit')
@require_login
def edit_profile():
    """Change personal details (and, for traders, the shop name and description)."""
    user = g.user
    data = json_body()
    editable = {'first_name', 'last_name', 'email', 'phone', 'store_name', 'store_description', 'bio'}
    fields = {key: str(data[key]).strip() for key in editable if key in data}
    if 'country' in data or 'phone_national' in data:          # country + phone in international form
        with db() as con:
            wanted = countries.valid_code(data.get('country')) or user.get('country') or countries.DEFAULT_COUNTRY
            if user['role'] == 'trader' and wanted != user.get('country'):
                return jsonify(error='A shop stays in the country it was opened in. Contact support to move it.'), 400
            crow = countries.country_row(con, wanted)
            if not crow or not crow['launched']:
                return jsonify(error='That country is not open on STECH MART yet.'), 400
            if 'phone_national' in data:
                phone, phone_error = countries.normalise_phone(crow, data.get('phone_national'))
                if phone_error:
                    return jsonify(error=phone_error), 400
                fields['phone'] = phone
            if wanted != user.get('country'):
                con.execute('UPDATE users SET country=%s WHERE id=%s', (wanted, user['id']))
                if not fields:
                    fields['phone'] = str(user.get('phone', ''))
    if user['role'] != 'trader':                       # buyers have no shop details
        fields.pop('store_name', None)
        fields.pop('store_description', None)
        fields.pop('bio', None)

    if 'email' in fields:
        fields['email'] = fields['email'].lower()
        if not EMAIL_PATTERN.match(fields['email']) or len(fields['email']) > 255:
            return jsonify(error='Enter a valid email address.'), 400
    if 'first_name' in fields and not 2 <= len(fields['first_name']) <= 80:
        return jsonify(error='First name must contain 2–80 characters.'), 400
    if 'last_name' in fields and not 2 <= len(fields['last_name']) <= 80:
        return jsonify(error='Last name must contain 2–80 characters.'), 400
    if 'store_name' in fields and not 1 <= len(fields['store_name']) <= 120:
        return jsonify(error='Shop name must contain 1–120 characters.'), 400
    if 'phone' in fields and len(fields['phone']) > 40:
        return jsonify(error='Phone number is too long.'), 400
    if 'store_description' in fields and len(fields['store_description']) > 1000:
        return jsonify(error='Shop description is too long (maximum 1000 characters).'), 400
    if 'bio' in fields:
        fields['bio'] = ' '.join(fields['bio'].split())           # one tidy line (typed line breaks become spaces)
        if len(fields['bio']) > BIO_MAX:
            return jsonify(error=f'Your bio can be {BIO_MAX} characters at most.'), 400
    if user['role'] == 'trader' and 'shop_hashtags' in data:
        tags, tag_error = clean_hashtags(data['shop_hashtags'], SHOP_TAG_LIMIT)
        if tag_error:
            return jsonify(error=tag_error), 400
        fields['shop_hashtags'] = tags
    new_email = fields.pop('email', None)
    if new_email is not None and new_email == str(user['email']).lower():
        new_email = None                                       # unchanged: nothing to confirm
    if not fields and new_email is None:
        return jsonify(error='No profile changes were provided.'), 400
    if new_email is not None:                                  # a new email needs the password and a code sent to the NEW address
        with db() as con:
            err = start_email_change(con, user, new_email, str(data.get('current_password', '')))
        if err:
            return err
        if not fields:
            return jsonify(message='We sent a 6-digit code to the new email. Enter it to finish the change.', email_pending=new_email, user=user)

    try:
        if 'phone' in fields and fields['phone'] != str(user.get('phone', '')):
            fields['phone_verified_at'] = None                 # a new number must be verified again
        with db() as con:
            row = con.execute('UPDATE users SET ' + ', '.join(f'{key}=%s' for key in fields)
                              + f' WHERE id=%s RETURNING {USER_COLUMNS}', (*fields.values(), user['id'])).fetchone()
        extra = {'email_pending': new_email} if new_email else {}
        return jsonify(message='Profile updated successfully.' + (' Enter the code we emailed to the new address to change your email.' if new_email else ''),
                       user=public_user(row), **extra)
    except psycopg.errors.UniqueViolation:
        return jsonify(error='That email is already in use.'), 409


@bp.post('/api/profile/password')
@require_login
def change_password():
    """Change the password. Other devices are signed out; this device gets a fresh token."""
    if too_many_requests('password', 5, 300):
        return _too_many()
    data = json_body()
    current, new = str(data.get('current_password', '')), str(data.get('new_password', ''))
    if not 8 <= len(new) <= 128:
        return jsonify(error='The new password must be between 8 and 128 characters.'), 400
    with db() as con:
        if g.user['role'] == 'trader':                  # a trader with a PIN must enter it first
            err = check_pin(con, g.user['id'], data.get('pin'))
            if err:
                return err
        row = con.execute('SELECT password_hash FROM users WHERE id=%s', (g.user['id'],)).fetchone()
        if not row or not check_password_hash(row['password_hash'], current):
            return jsonify(error='Your current password is incorrect.'), 400
        new_hash = generate_password_hash(new)
        con.execute('UPDATE users SET password_hash=%s, token_version=token_version+1 WHERE id=%s', (new_hash, g.user['id']))
        revoke_all_sessions(con, g.user['id'])
        sec.log_event(con, g.user['id'], 'password_changed')
        escrow_service.notify(con, g.user['id'], 'Your password was changed', 'If this was not you, reset your password now and contact support.', 'settings')
    return jsonify(message='Password changed. Other devices have been signed out.',
                   token=make_token(g.user['id'], new_hash, admin_mfa_verified=bool(g.user.get('_admin_mfa_verified'))))


# ----------------------------------------------------------------------------- images (Cloudinary)
@bp.post('/api/upload-image')
@require_login
def upload_image():
    """Upload a profile or product picture to Cloudinary (Render's disk is wiped on every deploy)."""
    if too_many_requests('upload-image', 80, 600):         # a product can now take 5 pictures, so the allowance is generous
        return _too_many()
    file = request.files.get('image')
    if not file or not file.filename:
        return jsonify(error='Choose an image file first.'), 400
    if file.mimetype not in {'image/jpeg', 'image/png', 'image/webp'}:
        return jsonify(error='Only JPG, PNG or WebP images are allowed.'), 400
    if not all(os.environ.get(name) for name in ('CLOUDINARY_CLOUD_NAME', 'CLOUDINARY_API_KEY', 'CLOUDINARY_API_SECRET')):
        return jsonify(error='Image storage is not configured yet. Add the Cloudinary variables on Render.'), 503
    try:
        result = cloudinary.uploader.upload(file, folder='s-market-place', resource_type='image',
                                            transformation=[{'width': 1200, 'height': 1200, 'crop': 'limit'}])
        return jsonify(url=result['secure_url'])
    except Exception:    # noqa: BLE001
        current_app.logger.exception('Cloudinary upload failed')
        return jsonify(error='Image upload failed. Please try again.'), 502


@bp.patch('/api/profile/image')
@require_login
def update_profile_image():
    """Save an uploaded picture as the user's profile picture."""
    url = str((json_body()).get('profile_image', '')).strip()
    if not url.startswith('https://') or len(url) > 500 or not image_service.cloudinary_public_id(url):
        return jsonify(error='Upload your picture through the site. Links to other websites are not accepted.'), 400
    with db() as con:
        old = con.execute('SELECT profile_image FROM users WHERE id=%s', (g.user['id'],)).fetchone()['profile_image']
        row = con.execute(f'UPDATE users SET profile_image=%s WHERE id=%s RETURNING {USER_COLUMNS}',
                          (url, g.user['id'])).fetchone()
        if old and old != url:
            image_service.queue_image_deletion(con, old)     # the old picture is no longer used
    return jsonify(message='Profile picture updated.', user=public_user(row))


@bp.patch('/api/profile/banner')
@require_role('trader')
def update_banner_image():
    """Set the banner across the top of the trader's shop page, or send "" to go back to the default one."""
    url = str(json_body().get('banner_image', '')).strip()
    if url and (len(url) > 500 or not url.startswith('https://') or not image_service.cloudinary_public_id(url)):
        return jsonify(error='Upload the banner picture through the site.'), 400
    with db() as con:
        old = con.execute('SELECT banner_image FROM users WHERE id=%s FOR UPDATE', (g.user['id'],)).fetchone()['banner_image']
        row = con.execute(f'UPDATE users SET banner_image=%s WHERE id=%s RETURNING {USER_COLUMNS}',
                          (url, g.user['id'])).fetchone()
        if old and old != url:
            image_service.queue_image_deletion(con, old)
    return jsonify(message='Banner updated.' if url else 'Banner removed. The default banner is back.', user=public_user(row))
