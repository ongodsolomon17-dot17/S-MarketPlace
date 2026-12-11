"""Hashtags: one clean, safe form ("#Skin Care!" -> "skincare") so they can be searched and cannot be used for stuffing."""
import re

PRODUCT_TAG_LIMIT, SHOP_TAG_LIMIT = 8, 10
TAG_MIN, TAG_MAX = 2, 30
# Words people stuff into posts to get seen. They say nothing about the product or the shop, so they are not stored.
NOISE = {'fyp', 'foryou', 'foryoupage', 'viral', 'trending', 'explore', 'explorepage', 'like4like', 'likeforlike', 'follow4follow',
         'followforfollow', 'followme', 'follow', 'instagood', 'instadaily', 'love', 'picoftheday', 'photooftheday', 'tagsforlikes'}


def clean_hashtags(raw, limit):
    """Return (list_of_clean_tags, error_message). Accepts a list or a text like "#Cosmetics, skincare #PortHarcourt"."""
    if raw in (None, ''):
        return [], None
    if isinstance(raw, str):
        items = re.split(r'[\s,;]+', raw.strip())
    elif isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        items = raw
    else:
        return None, 'The hashtags were not understood.'
    tags = []
    for item in items:
        tag = re.sub(r'[^0-9a-z]', '', item.lower())          # letters and digits only, no case, no '#'
        if not TAG_MIN <= len(tag) <= TAG_MAX or tag in NOISE or tag.isdigit():
            continue
        if len(set(tag)) == 1 or tag in tags:                 # "aaaaaa" and repeats add nothing
            continue
        tags.append(tag)
    if len(tags) > limit:
        return None, f'Use at most {limit} hashtags, the ones that describe it best.'
    return tags, None


def strip_hash(word):
    """A search word typed as #skincare is the same as skincare."""
    return word.lstrip('#')
