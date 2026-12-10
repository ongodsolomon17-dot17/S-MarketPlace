"""Cleaning up pictures in Cloudinary.

Cloudinary keeps every uploaded picture until we tell it to delete it. Whenever a picture
stops being used (a product is erased for good, a deal is removed, or a picture is replaced)
we put its address in a small "to delete" list (the `image_cleanup` table). A background job
then removes the pictures from Cloudinary.

Why a list instead of deleting on the spot?
  * It never slows down a customer's request.
  * If Cloudinary is busy or down, the job simply tries again a minute later.
  * Before deleting we double-check nothing else still uses the same picture.

Only pictures WE uploaded (folder "s-market-place") are ever touched. A picture a trader
pasted from another website is never deleted.
"""
import os
import re

import cloudinary.uploader

# https://res.cloudinary.com/<cloud>/image/upload/v123456/s-market-place/<id>.jpg  ->  s-market-place/<id>
OUR_IMAGE = re.compile(r'^https://res\.cloudinary\.com/[^/]+/image/upload/(?:v\d+/)?(s-market-place/[^/.]+)\.[A-Za-z0-9]+$')
MAX_ATTEMPTS = 10      # give up on a picture after this many failed tries (it is logged)
BATCH_SIZE = 10        # pictures handled per run


def cloudinary_public_id(url):
    """The Cloudinary id of one of OUR pictures, or None for anything else (empty, external, other folder)."""
    match = OUR_IMAGE.match(url or '')
    if not match:
        return None
    cloud = os.environ.get('CLOUDINARY_CLOUD_NAME')
    if cloud and not url.startswith(f'https://res.cloudinary.com/{cloud}/'):     # someone else's Cloudinary account
        return None
    return match.group(1)


def cloudinary_ready():
    """True when the three Cloudinary settings are present on this server."""
    return all(os.environ.get(name) for name in ('CLOUDINARY_CLOUD_NAME', 'CLOUDINARY_API_KEY', 'CLOUDINARY_API_SECRET'))


def queue_image_deletion(con, url):
    """Add a picture to the "to delete" list (ignored if it is not one of ours or is already listed)."""
    public_id = cloudinary_public_id(url)
    if public_id:
        con.execute('INSERT INTO image_cleanup(url, public_id) VALUES(%s,%s) ON CONFLICT (url) DO NOTHING', (url, public_id))


def is_still_used(con, public_id):
    """True if anything still shows this picture (so it must NOT be deleted).

    Compared by the picture's Cloudinary id, not the exact address: the same picture can be written
    several ways (another version number or file ending), and every one of them counts as "in use".
    """
    needle = f'/{public_id}.'
    row = con.execute(
        """SELECT 1 FROM products WHERE strpos(image, %(n)s) > 0 OR strpos(extra_images::text, %(n)s) > 0
           UNION ALL SELECT 1 FROM flash_deals WHERE strpos(image, %(n)s) > 0 OR strpos(extra_images::text, %(n)s) > 0
           UNION ALL SELECT 1 FROM users WHERE strpos(profile_image, %(n)s) > 0 OR strpos(banner_image, %(n)s) > 0
           UNION ALL SELECT 1 FROM disputes WHERE strpos(photo1, %(n)s) > 0 OR strpos(photo2, %(n)s) > 0
           LIMIT 1""", {'n': needle}).fetchone()
    return row is not None


def process_queue(con, logger):
    """Delete the listed pictures from Cloudinary. Returns how many were removed."""
    if not cloudinary_ready():
        return 0                                   # nothing we can do until Cloudinary is configured
    rows = con.execute('SELECT id, url, public_id, attempts FROM image_cleanup ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED',
                       (BATCH_SIZE,)).fetchall()
    removed = 0
    for row in rows:
        if is_still_used(con, row['public_id']):         # something else reuses this picture: keep it
            con.execute('DELETE FROM image_cleanup WHERE id=%s', (row['id'],))
            continue
        try:
            result = cloudinary.uploader.destroy(row['public_id'], resource_type='image', invalidate=True)
            if result.get('result') not in ('ok', 'not found'):      # "not found" = already gone, which is fine
                raise RuntimeError(f'Cloudinary answered: {result}')
            con.execute('DELETE FROM image_cleanup WHERE id=%s', (row['id'],))
            removed += 1
        except Exception as error:    # noqa: BLE001 - keep going; we retry on the next run
            attempts = row['attempts'] + 1
            if attempts >= MAX_ATTEMPTS:
                logger.error('Giving up deleting Cloudinary picture %s after %s tries: %s', row['public_id'], attempts, error)
                con.execute('DELETE FROM image_cleanup WHERE id=%s', (row['id'],))
            else:
                con.execute('UPDATE image_cleanup SET attempts=%s WHERE id=%s', (attempts, row['id']))
    return removed
