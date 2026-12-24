"""Stech AI image studio routes (see ai_image_service for the rules)."""
import json

from flask import Blueprint, g, jsonify

import ai_image_service as ai
from auth import require_login, require_perm, require_role
from database import db
from helpers import TOO_MANY_MESSAGE, int_arg, json_body, too_many_requests

bp = Blueprint('ai_image', __name__)


def _public_config(con, ref=None):
    settings = ai.get_settings(con)
    ready = ai.provider_ready()
    live = settings['enabled'] and ready
    return {
        'enabled': settings['enabled'], 'provider_ready': ready,
        'max_tries': settings['max_tries'], 'max_prompt': settings['max_prompt'],
        # a tool is "live" only when the admin switched the service and that tool on AND a provider is connected
        'features': {t: bool(live and settings['features'][t]) for t in ai.TOOLS},
        'remaining': ai.remaining(con, g.user['id'], ref, settings) if ref else settings['max_tries'],
    }


@bp.get('/api/ai-image/config')
@require_role('trader')
def ai_config():
    from flask import request
    ref = request.args.get('product_ref', '')
    ref = ref if ai.valid_ref(ref) else None
    with db() as con:
        return jsonify(config=_public_config(con, ref))


@bp.post('/api/ai-image/jobs')
@require_role('trader')
def create_job():
    if too_many_requests('ai-image', 20, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    data = json_body()
    ref, tool, preset = data.get('product_ref'), data.get('tool'), data.get('preset') or None
    if not ai.valid_ref(ref):
        return jsonify(error='Save or start the product first.'), 400
    if tool not in ai.TOOLS or (preset is not None and preset not in ai.PRESETS):
        return jsonify(error='Choose one of the AI tools.'), 400
    with db() as con:
        settings = ai.get_settings(con)
        if not settings['enabled'] or not settings['features'][tool]:
            return jsonify(error='This AI tool is coming soon.'), 403
        if ref.isdigit():                                   # a saved product must belong to this trader
            owner = con.execute('SELECT 1 FROM products WHERE id=%s AND trader_id=%s', (int(ref), g.user['id'])).fetchone()
            if not owner:
                return jsonify(error='That product is not yours.'), 403
        try:
            prompt = ai.clean_prompt(data.get('prompt'), settings['max_prompt'])
        except ValueError as error:
            return jsonify(error=str(error)), 400
        if not ai.provider_ready():                         # checked BEFORE counting, so nothing is used up
            return jsonify(error='The AI service is not connected yet. No attempt was used.'), 503
        if not ai.take_attempt(con, g.user['id'], ref, settings['max_tries']):
            return jsonify(error=f"You have used all {settings['max_tries']} AI edits for this product."), 409
        job = con.execute('INSERT INTO ai_image_jobs(trader_id, product_ref, tool, preset, prompt, status) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id',
                          (g.user['id'], ref, tool, preset, prompt, 'running')).fetchone()
        try:
            result = ai.run({'id': job['id'], 'tool': tool, 'preset': preset, 'prompt': prompt, 'trader_id': g.user['id'], 'product_ref': ref})
        except Exception:     # noqa: BLE001  the provider's fault never costs the trader an attempt
            ai.give_back_attempt(con, g.user['id'], ref)
            con.execute("UPDATE ai_image_jobs SET status='failed', error=%s, finished_at=NOW() WHERE id=%s", ('Provider did not return a picture.', job['id']))
            return jsonify(error='The AI could not make this picture. No attempt was used. Please try again.'), 502
        con.execute("UPDATE ai_image_jobs SET status='done', result_url=%s, finished_at=NOW() WHERE id=%s", (result, job['id']))
        left = ai.remaining(con, g.user['id'], ref, settings)
    return jsonify(job={'id': job['id'], 'status': 'done', 'result_url': result}, remaining=left)


# ----------------------------------------------------------------------------- admin
@bp.get('/api/admin/ai-image')
@require_perm('ai.manage')
def admin_get():
    with db() as con:
        settings = ai.get_settings(con)
        totals = con.execute("""SELECT COUNT(*)::int AS jobs,
                                       COUNT(*) FILTER (WHERE status='done')::int AS done,
                                       COUNT(*) FILTER (WHERE status='failed')::int AS failed
                                FROM ai_image_jobs WHERE created_at > NOW() - INTERVAL '30 days'""").fetchone()
        by_tool = con.execute("""SELECT tool, COUNT(*)::int AS n FROM ai_image_jobs
                                 WHERE created_at > NOW() - INTERVAL '30 days' GROUP BY tool ORDER BY n DESC""").fetchall()
    return jsonify(settings=settings, provider={'name': ai.provider_name() or None, 'ready': ai.provider_ready()},
                   usage={'last_30_days': totals, 'by_tool': [dict(r) for r in by_tool]})     # counts only: no prompts, no pictures


@bp.put('/api/admin/ai-image')
@require_perm('ai.manage')
def admin_put():
    data = json_body()
    with db() as con:
        cur = ai.get_settings(con)
        try:
            tries = int(data.get('max_tries', cur['max_tries']))
            plen = int(data.get('max_prompt', cur['max_prompt']))
        except (TypeError, ValueError):
            return jsonify(error='Numbers only, please.'), 400
        if not 1 <= tries <= 20 or not 20 <= plen <= 500:
            return jsonify(error='Attempts must be 1-20 and prompt length 20-500.'), 400
        features = dict(cur['features'])
        for t in ai.TOOLS:
            if t in (data.get('features') or {}):
                features[t] = bool(data['features'][t])
        enabled = bool(data['enabled']) if 'enabled' in data else cur['enabled']
        con.execute('UPDATE ai_image_settings SET enabled=%s, max_tries=%s, max_prompt=%s, features=%s::jsonb, updated_at=NOW() WHERE id=1',
                    (enabled, tries, plen, json.dumps(features)))
    return jsonify(settings={'enabled': enabled, 'max_tries': tries, 'max_prompt': plen, 'features': features})
