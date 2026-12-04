"""Compact wire companion of platform app.domain.duration_quantity.

Exact total exercise seconds, never an isometric hold or a rounded minute.
The standalone service cannot import the platform; parity is tested at the boundary.
"""
import re

MAX_DIGITS = 64
_WIRE = re.compile(r'(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)\Z')


def canonical_seconds(value):
    """Canonical positive decimal string; floats/exponents/NaN cannot enter."""
    if not isinstance(value, str) or not _WIRE.fullmatch(value):
        raise ValueError('duration_seconds must be a positive finite decimal string')
    whole, _, fraction = value.partition('.')
    whole, fraction = whole.lstrip('0'), fraction.rstrip('0')
    if not whole and not fraction:
        raise ValueError('duration_seconds must be positive')
    if len(whole) + len(fraction) > MAX_DIGITS:
        raise ValueError('duration_seconds exceeds the 64-digit storage contract')
    return (whole or '0') + ('.' + fraction if fraction else '')
