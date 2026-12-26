"""STECH MART SigLIP service: turns a picture into a fingerprint (embedding). Run it on its own small server; the shop calls it.

  POST /embed   multipart field "image"  +  header  Authorization: Bearer <SIGLIP_TOKEN>   ->  {"embedding": [...], "model": "...", "dim": 768}
  GET  /health  ->  {"ok": true}

Safety: every call needs the token (compared in constant time); pictures are read into memory, size-capped, checked to be real pictures,
never written to disk and never logged. No other route does anything.
"""
import hmac
import io
import os

from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from PIL import Image, ImageOps

MODEL_NAME = os.environ.get('SIGLIP_MODEL', 'google/siglip-base-patch16-224')
TOKEN = os.environ.get('SIGLIP_TOKEN', '').strip()
MAX_BYTES = 8 * 1024 * 1024

app = FastAPI(title='stech-siglip', docs_url=None, redoc_url=None, openapi_url=None)
_model = {}


def load():
    """Load the model once (the first start downloads it, about 400 MB)."""
    if _model:
        return _model
    import torch
    from transformers import AutoModel, AutoProcessor
    torch.set_num_threads(max(1, int(os.environ.get('SIGLIP_THREADS', '2'))))
    _model['processor'] = AutoProcessor.from_pretrained(MODEL_NAME)
    _model['model'] = AutoModel.from_pretrained(MODEL_NAME).eval()
    _model['torch'] = torch
    return _model


def embed_image(image):
    """PIL image -> list of floats (length 1 after normalising)."""
    m = load()
    with m['torch'].no_grad():
        inputs = m['processor'](images=image, return_tensors='pt')
        features = m['model'].get_image_features(**inputs)
        features = features / features.norm(dim=-1, keepdim=True)
    return features[0].tolist()


@app.on_event('startup')
def warm_up():
    if not TOKEN:
        raise RuntimeError('SIGLIP_TOKEN is not set: refusing to start an open service.')
    if os.environ.get('SIGLIP_SKIP_WARMUP') != '1':
        load()


@app.get('/health')
def health():
    return {'ok': True}


@app.post('/embed')
async def embed(image: UploadFile = File(...), authorization: str = Header(default='')):
    if not TOKEN or not hmac.compare_digest(authorization.encode(), f'Bearer {TOKEN}'.encode()):
        raise HTTPException(status_code=401, detail='unauthorised')
    raw = await image.read(MAX_BYTES + 1)
    if not raw or len(raw) > MAX_BYTES:
        raise HTTPException(status_code=413, detail='picture missing or too large')
    try:
        picture = Image.open(io.BytesIO(raw))
        if picture.format not in ('JPEG', 'PNG', 'WEBP'):
            raise ValueError('format')
        picture = ImageOps.exif_transpose(picture).convert('RGB')
    except Exception:    # noqa: BLE001
        raise HTTPException(status_code=400, detail='not a picture')
    picture.thumbnail((768, 768))
    vector = embed_image(picture)
    return {'embedding': vector, 'model': MODEL_NAME.split('/')[-1], 'dim': len(vector)}
