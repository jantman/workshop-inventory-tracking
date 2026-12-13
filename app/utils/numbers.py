"""Whole numbers from form fields and JSON bodies.

Author: Jason Antman, 2026.
"""

from decimal import Decimal
from typing import Any


def whole_number(value: Any) -> int:
    """``value`` as an int, refusing what ``int()`` would silently coerce.

    A form field's ``"3"`` reads as 3, as ``int()`` would. A JSON ``false`` or
    ``2.5`` does not: ``int()`` would make them 0 and 2, and a count of 0
    reported as success is the wrong answer. A float or Decimal with no
    fraction (``2.0``) is accepted.

    Raises:
        TypeError: ``value`` is a bool, or something ``int()`` cannot read.
        ValueError: ``value`` is a number with a fraction, or text that is not
            a whole number.
    """
    if isinstance(value, bool):
        raise TypeError(f"not a whole number: {value!r}")
    if isinstance(value, (float, Decimal)):
        try:
            whole = int(value)
        except (OverflowError, ValueError, ArithmeticError):
            raise ValueError(f"not a whole number: {value!r}")
        if whole != value:
            raise ValueError(f"not a whole number: {value!r}")
        return whole
    return int(value)
