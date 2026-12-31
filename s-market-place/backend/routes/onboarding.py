"""Account setup slides: what a new account still has to fill in, and which slides the person skipped.

The steps are worked out from the data itself (a photo is "done" because the account has one), so nothing can get out of
step with the real settings. Only the skipped keys and the "show the slides after sign-up" flag are stored.
"""
from flask import Blueprint, g, jsonify

import config
import email_service
import sms_service
from auth import require_login
from database import db
from helpers import json_body

bp = Blueprint('onboarding', __name__)


def _steps(con, user):
    uid, trader = user['id'], user['role'] == 'trader'
    row = con.execute('SELECT profile_image, bio, banner_image, store_description, email_verified_at, phone, phone_verified_at, '
                      'onboarding_skipped, onboarding_pending, onboarding_nag_off FROM users WHERE id=%s', (uid,)).fetchone()
    steps = [
        dict(key='photo', kind='image', title='Shop logo' if trader else 'Profile photo',
             text='Shoppers trust shops with a face. Add your logo or a clear photo.' if trader else 'Add a clear photo so traders and other shoppers know who you are.',
             done=bool(row['profile_image'])),
    ]
    if trader:
        has_pickup = bool(con.execute('SELECT 1 FROM trader_pickup_addresses WHERE trader_id=%s', (uid,)).fetchone())
        has_payout = bool(con.execute('SELECT 1 FROM payout_accounts WHERE trader_id=%s', (uid,)).fetchone())
        steps += [
            dict(key='bio', kind='text', field='bio', max=120, title='Short bio', text='One line about you or your shop, up to 120 characters.',
                 done=bool(row['bio'])),
            dict(key='shop', kind='text', field='store_description', max=600, long=True, title='About your shop',
                 text='Tell shoppers what you sell and why they should buy from you.', done=bool(row['store_description'])),
            dict(key='banner', kind='banner', title='Shop banner', text='A wide picture shown at the top of your shop page.', done=bool(row['banner_image'])),
            dict(key='pickup', kind='link', goto='#pickup-settings', cta='Open pickup address', title='Pickup address',
                 text='Where parcels are collected. Shoppers only ever see your area, never the exact pin.', done=has_pickup),
            dict(key='payout', kind='link', goto='#payout-form', cta='Open payout account', title='Payout account',
                 text='The bank account your earnings are paid into.', done=has_payout),
        ]
    if email_service.email_ready():
        steps.append(dict(key='email', kind='email', title='Verify your email', text='We will send a 6-digit code to your email address.', done=bool(row['email_verified_at'])))
    if sms_service.enabled() and sms_service.valid_phone(row['phone']):
        steps.append(dict(key='phone', kind='phone', title='Verify your phone', text='We will text a code to your phone number.', done=bool(row['phone_verified_at'])))
    return steps, list(row['onboarding_skipped'] or []), bool(row['onboarding_pending']), bool(row['onboarding_nag_off'])


@bp.get('/api/onboarding')
@require_login
def get_onboarding():
    with db() as con:
        steps, skipped, pending, nag_off = _steps(con, g.user)
    for s in steps:
        s['skipped'] = s['key'] in skipped and not s['done']
    todo = [s['key'] for s in steps if not s['done']]
    return jsonify(steps=steps, remaining=len(todo), nag_off=nag_off, titles=[s['title'] for s in steps if not s['done']][:4], auto=bool(pending and [k for k in todo if k not in skipped]))


@bp.post('/api/onboarding/skip')
@require_login
def skip_step():
    key = str(json_body().get('key', ''))
    with db() as con:
        steps, skipped, _, _ = _steps(con, g.user)
        if key not in [s['key'] for s in steps]:
            return jsonify(error='Unknown step.'), 400
        if key not in skipped:
            con.execute('UPDATE users SET onboarding_skipped = array_append(onboarding_skipped, %s) WHERE id=%s', (key, g.user['id']))
    return jsonify(ok=True)


@bp.post('/api/onboarding/unskip')
@require_login
def unskip_all():
    """"Complete your profile" in the More tab shows the skipped slides again."""
    with db() as con:
        con.execute("UPDATE users SET onboarding_skipped = '{}' WHERE id=%s", (g.user['id'],))
    return jsonify(ok=True)


@bp.post('/api/onboarding/finish')
@require_login
def finish():
    with db() as con:
        con.execute('UPDATE users SET onboarding_pending = FALSE WHERE id=%s', (g.user['id'],))
    return jsonify(ok=True)


@bp.post('/api/onboarding/nag-off')
@require_login
def nag_off():
    """"Don't show again" on the reminder pop-up (the slides stay reachable from Settings and the data itself)."""
    with db() as con:
        con.execute('UPDATE users SET onboarding_nag_off = TRUE WHERE id=%s', (g.user['id'],))
    return jsonify(ok=True)
