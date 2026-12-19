"""Exact integer timestamp validation shared by research and execution paths."""
from decimal import Decimal, InvalidOperation

import numpy as np


def integer_vector(values, name, *, positive=False):
    """Convert integer-like values to int64 without float64 precision loss.

    Floats are accepted only when integral and within float64's exact-integer
    range. Values outside int64 are rejected before NumPy conversion can wrap.
    """
    raw = np.asarray(values, dtype=object)
    if raw.ndim != 1:
        raise ValueError("%s must be one-dimensional" % name)

    lower = 1 if positive else 0
    upper = np.iinfo(np.int64).max
    converted = []
    for value in raw:
        if isinstance(value, (bool, np.bool_)):
            raise ValueError("%s must contain integers, not booleans" % name)
        if isinstance(value, (float, np.floating)) and np.isfinite(value) and abs(value) > 2 ** 53:
            raise ValueError("%s contains a float outside the exact-integer range" % name)
        try:
            number = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("%s must contain finite integers" % name)
        if not number.is_finite() or number != number.to_integral_value():
            raise ValueError("%s must contain finite integers" % name)
        if number < lower or number > upper:
            raise ValueError("%s must contain valid int64 values" % name)
        converted.append(int(number))
    return np.asarray(converted, dtype=np.int64)
