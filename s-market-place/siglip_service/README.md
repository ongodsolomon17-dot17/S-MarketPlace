# STECH MART SigLIP service

Gives the shop a fingerprint for any picture, so "search by photo" can find look-alike products without paying per search.

## Set it up (when you move to a paid Render plan)
1. Render -> New -> **Web Service** -> this repo, **Root Directory** `siglip_service`, **Runtime: Docker**. Pick an instance with **at least 2 GB RAM** (the base model needs ~1.5 GB).
2. Environment: `SIGLIP_TOKEN` = a long random secret (for example `python -c "import secrets;print(secrets.token_urlsafe(48))"`). Optional: `SIGLIP_MODEL` (default `google/siglip-base-patch16-224`), `SIGLIP_THREADS` (default 2).
3. On the **backend** service add: `SIGLIP_URL` = the new service's https address, and `SIGLIP_TOKEN` = the same secret.
4. Admin -> Stech AI -> Search by photo -> choose **SigLIP** -> Save -> **Index products now**.

Fingerprints from different engines cannot be compared, so switching engines re-fingerprints the products once (the admin button does it).
Keep the token secret: it is only on Render, never in the frontend.
