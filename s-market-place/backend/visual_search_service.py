"""Photo search by look-alike: every product picture gets a small "fingerprint" (an embedding); a shopper's photo gets one too and
the products whose fingerprints are closest are shown. No per-search guessing of names, and the shopper's photo is never stored.

Two engines (the admin picks which one is active; a third choice, "vision", is the older name-guessing method in photo_search_service):
  roboflow  hosted CLIP embeddings.   Render: ROBOFLOW_API_KEY   (optional ROBOFLOW_API_URL, https only; ROBOFLOW_CLIP_VERSION, default ViT-B-16)
  siglip    your own SigLIP service.  Render: SIGLIP_URL (https) + SIGLIP_TOKEN        (the service lives in /siglip_service)
An engine without its settings is OFF. Nothing ever falls back to a different engine or company on its own.
Fingerprints of different engines cannot be compared, so each is stored under its engine's name and only the active engine's are searched.
Needs the pgvector extension (backend/sql/enable_pgvector.sql).
"""
import base64
import math
import os
from urllib.parse import urlparse

import requests

import config

ENGINES = ('roboflow', 'siglip')
TIMEOUT = 40
THUMB = 'w_512,h_512,c_limit,q_auto:good,f_jpg'


class NotConnected(Exception):
    pass


class EmbedFailed(Exception):
    pass


def _https_base(url, allowed_hosts=None):
    url = (url or '').strip().rstrip('/')
    parsed = urlparse(url)
    if parsed.scheme == 'https' and parsed.hostname and (allowed_hosts is None or any(parsed.hostname == h or parsed.hostname.endswith('.' + h) for h in allowed_hosts)):
        return url
    if config.LOCAL_DEV and parsed.scheme == 'http' and parsed.hostname in ('127.0.0.1', 'localhost') and allowed_hosts is None:
        return url                                   # only when hand-coding on your own computer
    return ''


def _roboflow_base():
    return _https_base(os.environ.get('ROBOFLOW_API_URL') or 'https://infer.roboflow.com', ['roboflow.com'])


def _siglip_base():
    return _https_base(os.environ.get('SIGLIP_URL'))


def ready(engine):
    if engine == 'roboflow':
        return bool(os.environ.get('ROBOFLOW_API_KEY', '').strip() and _roboflow_base())
    if engine == 'siglip':
        return bool(os.environ.get('SIGLIP_TOKEN', '').strip() and _siglip_base())
    return False


def normalize(vector):
    """Make the vector length 1, so "closest" is the same as "highest cosine similarity" whatever the engine."""
    vector = [float(x) for x in vector]
    size = math.sqrt(sum(x * x for x in vector))
    if not vector or not size or size != size:
        raise EmbedFailed('empty fingerprint')
    return [x / size for x in vector]


def _roboflow(image):
    body = {'image': {'type': 'base64', 'value': base64.b64encode(image).decode()}}
    version = (os.environ.get('ROBOFLOW_CLIP_VERSION') or '').strip()
    if version:
        body['clip_version_id'] = version
    r = requests.post(_roboflow_base() + '/clip/embed_image', json=body, timeout=TIMEOUT,
                      headers={'Authorization': f"Bearer {os.environ['ROBOFLOW_API_KEY'].strip()}"})
    if r.status_code != 200:
        raise EmbedFailed(f'roboflow {r.status_code}')
    data = r.json()
    vectors = data.get('embeddings') if isinstance(data, dict) else None
    if not vectors or not isinstance(vectors[0], list):
        raise EmbedFailed('roboflow: unexpected answer')
    return vectors[0]


def _siglip(image):
    r = requests.post(_siglip_base() + '/embed', files={'image': ('photo.jpg', image, 'image/jpeg')}, timeout=TIMEOUT,
                      headers={'Authorization': f"Bearer {os.environ['SIGLIP_TOKEN'].strip()}"})
    if r.status_code != 200:
        raise EmbedFailed(f'siglip {r.status_code}')
    data = r.json()
    vector = data.get('embedding') if isinstance(data, dict) else None
    if not isinstance(vector, list):
        raise EmbedFailed('siglip: unexpected answer')
    return vector


_RUN = {'roboflow': _roboflow, 'siglip': _siglip}


def embed(engine, image):
    """JPEG bytes -> normalised fingerprint (list of floats)."""
    if engine not in _RUN or not ready(engine):
        raise NotConnected()
    try:
        return normalize(_RUN[engine](image))
    except (requests.RequestException, ValueError, TypeError, KeyError) as error:
        raise EmbedFailed(str(error)) from error


def vector_text(vector):
    return '[' + ','.join(f'{x:.6g}' for x in vector) + ']'


# ----------------------------------------------------------------------------- the index
def pgvector_ready(con):
    return con.execute("SELECT 1 FROM pg_extension WHERE extname='vector'").fetchone() is not None and \
        con.execute("SELECT to_regclass('public.product_embeddings') AS t").fetchone()['t'] is not None


def thumbnail_url(url):
    """A 512px version of one of OUR Cloudinary pictures (small and fast to send to the engine); anything else is not indexed."""
    parsed = urlparse(url or '')
    if parsed.scheme != 'https' or parsed.hostname != 'res.cloudinary.com' or '/image/upload/' not in parsed.path:
        return None
    return url.replace('/image/upload/', f'/image/upload/{THUMB}/', 1)


_PENDING = """FROM products p LEFT JOIN product_embeddings e ON e.product_id = p.id AND e.model = %s
              WHERE p.is_active AND p.image LIKE 'https://res.cloudinary.com/%%'
                AND (e.product_id IS NULL OR e.image_url <> p.image
                     OR (e.embedding IS NULL AND e.error_at < NOW() - INTERVAL '1 day'))"""


def counts(con, engine):
    eligible = con.execute("SELECT COUNT(*)::int AS n FROM products WHERE is_active AND image LIKE 'https://res.cloudinary.com/%'").fetchone()['n']
    pending = con.execute('SELECT COUNT(*)::int AS n ' + _PENDING, (engine,)).fetchone()['n']
    indexed = con.execute('SELECT COUNT(*)::int AS n FROM product_embeddings e JOIN products p ON p.id=e.product_id WHERE e.model=%s AND e.embedding IS NOT NULL AND e.image_url = p.image AND p.is_active', (engine,)).fetchone()['n']
    return {'eligible': eligible, 'indexed': indexed, 'pending': pending}


def has_work(con, engine):
    return con.execute('SELECT 1 ' + _PENDING + ' LIMIT 1', (engine,)).fetchone() is not None


def index_batch(engine, limit=8):
    """Fingerprint up to `limit` pictures that are new or changed. The slow network part holds no database connection."""
    from database import db
    import ai_image_service as ai
    with db() as con:
        rows = con.execute('SELECT p.id, p.image ' + _PENDING + ' ORDER BY p.id DESC LIMIT %s', (engine, limit)).fetchall()
    done = failed = 0
    for row in rows:
        vector, error = None, False
        try:
            thumb = thumbnail_url(row['image'])
            if not thumb:
                raise EmbedFailed('not one of our pictures')
            data, _ = ai._download(thumb, ['res.cloudinary.com'])
            vector = vector_text(embed(engine, data))
        except (EmbedFailed, ai.ProviderFailed):
            error = True
        except NotConnected:
            break
        with db() as con:
            con.execute("""INSERT INTO product_embeddings(product_id, model, image_url, embedding, error_at)
                           VALUES (%s, %s, %s, %s::vector, CASE WHEN %s THEN NOW() END)
                           ON CONFLICT (product_id, model) DO UPDATE SET image_url=EXCLUDED.image_url, embedding=EXCLUDED.embedding, error_at=EXCLUDED.error_at, created_at=NOW()""",
                        (row['id'], engine, row['image'], vector, error))
        failed += error
        done += not error
    with db() as con:
        left = con.execute('SELECT COUNT(*)::int AS n ' + _PENDING, (engine,)).fetchone()['n']
    return {'done': done, 'failed': failed, 'pending': left}


def similar_ids(con, engine, vector, min_similarity, limit=24):
    """[(product_id, similarity)] best first. Cosine similarity of normalised vectors, so 1.0 = identical."""
    rows = con.execute("""SELECT e.product_id, 1 - (e.embedding <=> %s::vector) AS sim
                          FROM product_embeddings e JOIN products p ON p.id = e.product_id
                          WHERE e.model = %s AND e.embedding IS NOT NULL AND p.is_active AND p.stock > 0 AND e.image_url = p.image
                          ORDER BY e.embedding <=> %s::vector LIMIT %s""", (vector_text(vector), engine, vector_text(vector), limit)).fetchall()
    return [(r['product_id'], float(r['sim'])) for r in rows if float(r['sim']) >= min_similarity]
