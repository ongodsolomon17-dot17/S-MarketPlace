"""Stech AI image studio routes (see ai_image_service for the rules)."""
import io
import json

import cloudinary.uploader
from flask import Blueprint, current_app, g, jsonify, request
from PIL import Image, ImageOps

import ai_image_service as ai
import visual_search_service as vs
import image_service
from auth import require_perm, require_role
from database import db
from helpers import TOO_MANY_MESSAGE, json_body, too_many_requests

bp = Blueprint('ai_image', __name__)
MAX_UPLOAD = 8 * 1024 * 1024
SEND_SIDE = 1536                      # what is sent to the provider: smaller = cheaper and faster, and strips hidden picture data


def _config(con):
    settings = ai.get_settings(con)
    mine = ai.allowance(con, g.user['id'], settings)
    return {
        'enabled': settings['enabled'], 'max_prompt': settings['max_prompt'],
        # a tool is live only when the admin switched the service AND that tool on, AND that tool's own provider is connected
        'features': {t: bool(settings['enabled'] and settings['features'][t] and ai.tool_ready(t)) for t in ai.TOOLS},
        'remaining': mine['remaining'], 'total': mine['total'], 'resets_in': mine['resets_in'], 'subscriber': mine['subscriber'],
        'free_total': settings['max_tries'], 'subscribed_total': settings['max_tries_subscribed'],
    }


@bp.get('/api/ai-image/config')
@require_role('trader')
def ai_config():
    with db() as con:
        return jsonify(config=_config(con))


def _prepare_image(file):
    """Check the uploaded picture is a real picture, fix its rotation and shrink it. Returns JPEG bytes."""
    raw = file.read(MAX_UPLOAD + 1)
    if not raw or len(raw) > MAX_UPLOAD:
        raise ValueError('That picture is too large.')
    try:
        image = Image.open(io.BytesIO(raw))
        if image.format not in ('JPEG', 'PNG', 'WEBP'):
            raise ValueError('Only JPG, PNG or WebP pictures.')
        image = ImageOps.exif_transpose(image).convert('RGB')
    except ValueError:
        raise
    except Exception as error:      # noqa: BLE001
        raise ValueError('That file is not a picture we can open.') from error
    image.thumbnail((SEND_SIDE, SEND_SIDE))
    out = io.BytesIO()
    image.save(out, 'JPEG', quality=92)
    return out.getvalue()


@bp.post('/api/ai-image/jobs')
@require_role('trader')
def create_job():
    if too_many_requests('ai-image', 20, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    tool, preset = request.form.get('tool'), request.form.get('preset') or None
    if tool not in ai.TOOLS or (preset is not None and preset not in ai.PRESETS):
        return jsonify(error='Choose one of the AI tools.'), 400
    file = request.files.get('image')
    if not file:
        return jsonify(error='There is no picture to edit.'), 400
    trader = g.user['id']
    with db() as con:                                       # 1. checks, then take ONE token and commit it
        settings = ai.get_settings(con)
        if not settings['enabled'] or not settings['features'][tool]:
            return jsonify(error='This AI tool is coming soon.'), 403
        try:
            prompt = ai.clean_prompt(request.form.get('prompt'), settings['max_prompt'])
            image = _prepare_image(file)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        if not ai.tool_ready(tool):                         # checked BEFORE counting, so nothing is used up
            return jsonify(error='The AI service is not connected yet. No edit was used.'), 503
        if not image_service.cloudinary_ready():
            return jsonify(error='Image storage is not set up yet. No edit was used.'), 503
        mine = ai.allowance(con, trader, settings)
        if not ai.take_token(con, trader, mine['base']):
            return jsonify(error=f"You have used all {mine['total']} of your AI edits. They come back 24 hours after the last one was used."), 409
        job = con.execute("INSERT INTO ai_image_jobs(trader_id, product_ref, tool, preset, prompt, status) VALUES (%s,'-',%s,%s,%s,'running') RETURNING id",
                          (trader, tool, preset, prompt)).fetchone()
    result_url, failure = None, None
    try:                                                    # 2. the slow part runs with no database connection held
        picture, mime = ai.run(tool, {'id': job['id'], 'preset': preset, 'prompt': prompt}, image, 'image/jpeg')
        upload = cloudinary.uploader.upload(io.BytesIO(picture), folder='s-market-place', resource_type='image',
                                            transformation=[{'width': 1600, 'height': 1600, 'crop': 'limit'}])
        result_url = upload['secure_url']
    except Exception as error:      # noqa: BLE001  the provider's fault never costs the trader a token
        current_app.logger.warning('AI image job %s failed: %s', job['id'], error)
        failure = 'The AI could not make this picture.'
    with db() as con:                                       # 3. finish: keep the result, or hand the token back
        if failure:
            ai.give_back_token(con, trader)
            con.execute("UPDATE ai_image_jobs SET status='failed', error=%s, finished_at=NOW() WHERE id=%s", (failure, job['id']))
            return jsonify(error=f'{failure} No edit was used. Please try again.'), 502
        con.execute("UPDATE ai_image_jobs SET status='done', result_url=%s, finished_at=NOW() WHERE id=%s", (result_url, job['id']))
        left_info = ai.allowance(con, trader, ai.get_settings(con))
    return jsonify(job={'id': job['id'], 'status': 'done', 'result_url': result_url, 'download_url': ai.download_url(result_url)}, remaining=left_info['remaining'], resets_in=left_info['resets_in'])


# ----------------------------------------------------------------------------- admin
def _visual_status(con, active):
    """Which look-alike engines are connected, whether pgvector is on, and how many product pictures are fingerprinted (counts only)."""
    pg = vs.pgvector_ready(con)
    engines = {}
    for name in vs.ENGINES:
        engines[name] = {'ready': vs.ready(name), **(vs.counts(con, name) if pg else {'eligible': 0, 'indexed': 0, 'pending': 0})}
    return {'active': active, 'pgvector': pg, 'engines': engines}


@bp.post('/api/admin/ai-image/visual-index')
@require_perm('ai.manage')
def admin_visual_index():
    """Fingerprint the next few product pictures for the ACTIVE engine (the admin screen calls this until nothing is pending)."""
    with db() as con:
        engine = con.execute('SELECT photo_search_engine FROM ai_image_settings WHERE id=1').fetchone()['photo_search_engine']
        if engine not in vs.ENGINES or not vs.ready(engine):
            return jsonify(error='Choose Roboflow or SigLIP above, and connect it on Render first.'), 400
        if not vs.pgvector_ready(con):
            return jsonify(error='pgvector is not enabled on the database. Run backend/sql/enable_pgvector.sql once.'), 400
    return jsonify(engine=engine, **vs.index_batch(engine, 8))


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
    import photo_search_service as ps
    row = None
    with db() as con:
        row = con.execute('SELECT photo_search, photo_search_daily, product_identify_daily, photo_search_engine, visual_min_similarity FROM ai_image_settings WHERE id=1').fetchone()
        visual = _visual_status(con, row['photo_search_engine'])
    settings['photo_search'] = bool(row['photo_search']); settings['photo_search_daily'] = int(row['photo_search_daily']); settings['product_identify_daily'] = int(row['product_identify_daily'])
    settings['photo_search_engine'] = row['photo_search_engine']; settings['visual_min_similarity'] = float(row['visual_min_similarity'])
    return jsonify(settings=settings, providers=ai.provider_summary(), adapters=sorted(ai.ADAPTERS),
                   visual=visual, vision={'provider': ps.provider() or None, 'ready': ps.ready(), 'adapters': sorted(ps.ADAPTERS)},
                   usage={'last_30_days': totals, 'by_tool': [dict(r) for r in by_tool]})     # counts only: no prompts, no pictures


@bp.put('/api/admin/ai-image')
@require_perm('ai.manage')
def admin_put():
    data = json_body()
    with db() as con:
        cur = ai.get_settings(con)
        try:
            tries = int(data.get('max_tries', cur['max_tries']))
            tries_sub = int(data.get('max_tries_subscribed', cur['max_tries_subscribed']))
            plen = int(data.get('max_prompt', cur['max_prompt']))
        except (TypeError, ValueError):
            return jsonify(error='Numbers only, please.'), 400
        if not 0 <= tries <= 100 or not 0 <= tries_sub <= 1000 or not 20 <= plen <= 500:
            return jsonify(error='Free edits 0-100, subscriber edits 0-1000, prompt length 20-500.'), 400
        features = dict(cur['features'])
        for t in ai.TOOLS:
            if t in (data.get('features') or {}):
                features[t] = bool(data['features'][t])
        enabled = bool(data['enabled']) if 'enabled' in data else cur['enabled']
        if 'photo_search' in data or 'photo_search_daily' in data:
            try:
                daily = int(data.get('photo_search_daily', 15))
            except (TypeError, ValueError):
                return jsonify(error='Numbers only, please.'), 400
            if not 1 <= daily <= 500:
                return jsonify(error='Photo searches per person per day: 1-500.'), 400
            try:
                ident = int(data.get('product_identify_daily', 40))
            except (TypeError, ValueError):
                return jsonify(error='Numbers only, please.'), 400
            if not 1 <= ident <= 1000:
                return jsonify(error='AI identifications per trader per day: 1-1000.'), 400
            engine = str(data.get('photo_search_engine') or 'vision')
            if engine not in ('vision',) + vs.ENGINES:
                return jsonify(error='Choose Roboflow, SigLIP or Vision AI.'), 400
            try:
                min_sim = float(data.get('visual_min_similarity', 0.6))
            except (TypeError, ValueError):
                return jsonify(error='Numbers only, please.'), 400
            if not 0.3 <= min_sim <= 0.95:
                return jsonify(error='Minimum similarity: 0.30-0.95.'), 400
            con.execute('UPDATE ai_image_settings SET photo_search=%s, photo_search_daily=%s, product_identify_daily=%s, photo_search_engine=%s, visual_min_similarity=%s WHERE id=1',
                        (bool(data.get('photo_search')), daily, ident, engine, min_sim))
        con.execute('UPDATE ai_image_settings SET enabled=%s, max_tries=%s, max_tries_subscribed=%s, max_prompt=%s, features=%s::jsonb, updated_at=NOW() WHERE id=1',
                    (enabled, tries, tries_sub, plen, json.dumps(features)))
    return jsonify(settings={'enabled': enabled, 'max_tries': tries, 'max_tries_subscribed': tries_sub, 'max_prompt': plen, 'features': features})
