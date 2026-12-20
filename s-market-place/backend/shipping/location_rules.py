"""Validation for addresses with coordinates, shared by buyer addresses and trader collection addresses."""
import config
from shipping.maps_service import valid_coordinates

TEXT_FIELDS = (('address', 300, True), ('city', 80, True), ('state', 80, True), ('area', 120, False), ('landmark', 160, False))


def clean_location(data, require_coords):
    """Returns (clean dict, error text). Coordinates must be real numbers inside the delivery country."""
    clean = {}
    for key, size, required in TEXT_FIELDS:
        value = str(data.get(key, '') or '').strip()
        if required and not value:
            return None, f'Please fill in {key}.'
        if len(value) > size:
            return None, f'{key.capitalize()} is too long (up to {size} characters).'
        clean[key] = value
    country = str(data.get('country') or config.DELIVERY_COUNTRY).strip().lower()
    if len(country) != 2 or not country.isalpha():
        return None, 'Country must be a two-letter code.'
    clean['country'] = country
    lat, lng = data.get('latitude'), data.get('longitude')
    if lat in (None, '') and lng in (None, ''):
        if require_coords:
            return None, 'Please pick the location on the map, use GPS or choose a suggestion so we know exactly where it is.'
        clean.update(latitude=None, longitude=None, geo_source='none', place_id='')
        return clean, None
    if isinstance(lat, bool) or isinstance(lng, bool) or not valid_coordinates(lat, lng, clean['country']):
        return None, 'That location is outside the area we deliver to or is not valid.'
    clean['latitude'], clean['longitude'] = round(float(lat), 6), round(float(lng), 6)
    source = str(data.get('geo_source') or 'pin')
    clean['geo_source'] = source if source in ('gps', 'search', 'pin') else 'pin'
    clean['place_id'] = str(data.get('place_id') or '')[:300]
    return clean, None
