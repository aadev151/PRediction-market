"""Integer money. Every amount is in minor units (cents)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import ROUND_HALF_EVEN, Decimal

_AMOUNT = re.compile(r"(\d{1,12})(?:\.(\d{1,2}))?")


def parse_amount(text: str) -> int:
    m = _AMOUNT.fullmatch(text.strip())
    if m is None:
        raise ValueError(f"not an amount: {text!r}")
    return int(m[1]) * 100 + int((m[2] or "").ljust(2, "0"))


def convert(amount: int, rate: Decimal) -> int:
    return int((Decimal(amount) * rate).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def split(amount: int, weights: Sequence[int]) -> list[int]:
    """Split by weight; the leftover cents go to the largest remainders, first one first."""
    total = sum(weights)
    if amount < 0 or total <= 0 or min(weights) < 0:
        raise ValueError("need a non-negative amount and positive weights")
    parts = [amount * w // total for w in weights]
    by_remainder = sorted(range(len(weights)), key=lambda i: -(amount * weights[i] % total))
    for i in by_remainder[: amount - sum(parts)]:
        parts[i] += 1
    return parts
