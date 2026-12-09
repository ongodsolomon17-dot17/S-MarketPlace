"""Delivery money is integer kobo from start to finish. Naira (the rest of the app) is converted only at the edges."""
from decimal import ROUND_HALF_UP, Decimal


def naira_to_kobo(amount):
    return int((Decimal(str(amount)) * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def kobo_to_naira(kobo):
    return Decimal(int(kobo)) / 100


def ceil_div(a, b):
    """Integer ceiling of a / b for non-negative integers."""
    return -(-a // b)


def round_up(value, step):
    return ceil_div(value, step) * step
