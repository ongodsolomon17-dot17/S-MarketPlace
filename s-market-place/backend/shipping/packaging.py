"""Turns the products of ONE trader's shipment into cartons and a chargeable weight.

Rules (all integers, grams and cubic centimetres):
- Units of a product go into cartons of at most `units_per_package` units each.
- A carton of k units is the product's box with the SMALLEST side stacked k times (never all three sides multiplied).
- Volumetric weight = carton volume / volumetric divisor (cm3 per kg). Products without a size count by weight only.
- The shipment's chargeable weight = the larger of total actual weight and total volumetric weight.
"""
from dataclasses import dataclass
from decimal import Decimal

from shipping.money import ceil_div


class ShippingDataError(Exception):
    """A product is missing information needed to price its delivery."""


@dataclass
class ShipLine:
    product_id: int
    name: str
    quantity: int
    weight_kg: Decimal | None
    dims_cm: tuple | None          # (length, width, height) as Decimals, or None
    units_per_package: int = 1
    paid_delivery: bool = True     # False = the seller offers free delivery on this item (the seller covers its share of the fee)


def grams(kg):
    return int((Decimal(str(kg)) * 1000).to_integral_value(rounding='ROUND_HALF_UP'))


def _carton_volume_cm3x10(dims, units):
    """Volume in tenth-cm3 units, kept integer: dims have one decimal, so L*W*H*10^3 / 10^3 ... we scale each side by 10."""
    sides = sorted((int(Decimal(str(d)) * 10) for d in dims), reverse=True)     # tenth-cm integers, longest first
    length, width, height = sides
    return length * width * height * units                                    # tenth-cm^3 * 1000


def build_packages(lines, divisor):
    """Returns {'packages': [...], 'actual_g', 'volumetric_g', 'chargeable_g'} for one shipment."""
    if not lines:
        raise ShippingDataError('There is nothing to ship.')
    packages, actual_g, volume_x1000 = [], 0, 0
    for line in lines:
        if line.quantity < 1:
            raise ShippingDataError(f'Quantity for {line.name} is not valid.')
        if line.weight_kg is None:
            raise ShippingDataError(f'{line.name} has no shipping weight yet, so its delivery cannot be priced.')
        unit_g = grams(line.weight_kg)
        remaining = line.quantity
        while remaining > 0:
            k = min(remaining, max(1, line.units_per_package))
            remaining -= k
            vol = _carton_volume_cm3x10(line.dims_cm, k) if line.dims_cm else 0
            packages.append({'product_id': line.product_id, 'name': line.name, 'units': k, 'weight_g': unit_g * k,
                             'dims_cm': [float(Decimal(str(d))) for d in line.dims_cm] if line.dims_cm else None,
                             'carton_dims_cm': _carton_dims(line.dims_cm, k) if line.dims_cm else None})
            actual_g += unit_g * k
            volume_x1000 += vol
    # volume_x1000 is cm3 * 1000 (each side was x10). volumetric kg = cm3 / divisor  ->  grams = cm3 * 1000 / divisor = volume_x1000 / divisor
    volumetric_g = ceil_div(volume_x1000, divisor)
    return {'packages': packages, 'actual_g': actual_g, 'volumetric_g': volumetric_g, 'chargeable_g': max(actual_g, volumetric_g)}


def _carton_dims(dims, units):
    length, width, height = sorted((float(Decimal(str(d))) for d in dims), reverse=True)
    return [length, width, round(height * units, 1)]
