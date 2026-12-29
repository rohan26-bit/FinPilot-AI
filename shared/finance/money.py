# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Monetary parsing, validation, and Indian Rupee (INR) formatting using Decimal and integer paise."""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CURRENCY_CODE = "INR"
CURRENCY_SYMBOL = "₹"

# Matches optional ₹/INR/Rs prefix, optional sign, digits (with or without commas), and optional decimal fraction.
_MONEY_PATTERN = re.compile(
    r"^\s*(?:₹|INR|Rs\.?)?\s*([+-]?[0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:rupees?|inr)?\s*$",
    re.IGNORECASE,
)
_UNSUPPORTED_CURRENCY_RE = re.compile(
    r"(?:\$|€|£|¥|\b(?:USD|EUR|GBP|JPY|AUD|CAD|SGD|AED)\b)",
    re.IGNORECASE,
)
_VALID_INT_GROUPING_RE = re.compile(
    r"^(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})*,[0-9]{3})$"
)


class MoneyValidationError(ValueError):
    """Raised when a monetary input is invalid, non-finite, or has excessive precision."""


def parse_inr_to_paise(
    value: int | str | Decimal,
    *,
    allow_zero: bool = False,
    allow_negative: bool = False,
    max_rupees: int = 100_000_000,
) -> int:
    """Parse an INR amount into exact integer paise.

    - Rejects binary `float` inputs directly to prevent float precision bugs.
    - Rejects unsupported non-INR currency symbols/codes.
    - Validates comma digit grouping (ungrouped, Indian 2-2-3, or standard 3-3).
    - Rejects inputs with more than 2 decimal places instead of silently rounding.
    - Uses `Decimal` for exact base-10 conversion to paise (`amount * 100`).
    """
    if isinstance(value, bool):
        raise MoneyValidationError("Boolean values are not valid monetary amounts.")
    if isinstance(value, float):
        raise MoneyValidationError(
            "Binary float monetary inputs are prohibited; pass string, int, or Decimal."
        )

    if isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, Decimal):
        dec = value
    elif isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            raise MoneyValidationError("Monetary amount cannot be empty.")
        if _UNSUPPORTED_CURRENCY_RE.search(cleaned):
            raise MoneyValidationError(f"Unsupported currency in monetary amount: {value!r} (only INR is supported).")
        match = _MONEY_PATTERN.match(cleaned)
        if not match:
            raise MoneyValidationError(f"Invalid INR monetary format: {value!r}")
        raw_num = match.group(1)
        unsigned_num = raw_num.lstrip("+-")
        int_part = unsigned_num.split(".", 1)[0]
        if "," in int_part and not _VALID_INT_GROUPING_RE.match(int_part):
            raise MoneyValidationError(f"Invalid digit comma grouping in INR amount: {value!r}")
        numeric_str = raw_num.replace(",", "")
        try:
            dec = Decimal(numeric_str)
        except InvalidOperation as exc:
            raise MoneyValidationError(f"Cannot parse monetary amount: {value!r}") from exc
    else:
        raise MoneyValidationError(f"Unsupported monetary input type: {type(value).__name__}")

    if not dec.is_finite():
        raise MoneyValidationError("Monetary amount must be finite.")

    # Reject > 2 decimal places rather than silently rounding user-entered values.
    normalized = dec.normalize()
    exponent = normalized.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise MoneyValidationError(
            f"Amount {value!r} exceeds 2 decimal places (paise precision)."
        )

    if not allow_negative and dec < 0:
        raise MoneyValidationError("Monetary amount cannot be negative.")
    if not allow_zero and dec == 0:
        raise MoneyValidationError("Monetary amount must be greater than zero.")

    if abs(dec) > Decimal(max_rupees):
        raise MoneyValidationError(f"Monetary amount exceeds maximum allowed limit ({max_rupees} INR).")

    paise_dec = dec * Decimal(100)
    if paise_dec != paise_dec.to_integral_value():
        raise MoneyValidationError(f"Amount {value!r} does not convert cleanly to integer paise.")

    return int(paise_dec)


def paise_to_decimal_inr(paise: int) -> Decimal:
    """Convert integer paise to a quantized 2-decimal-place INR Decimal."""
    if isinstance(paise, bool) or not isinstance(paise, int):
        raise MoneyValidationError("Paise value must be an integer.")
    return (Decimal(paise) / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def format_paise_plain(paise: int) -> str:
    """Format integer paise as plain decimal INR string without symbol or grouping (e.g., '1500.00')."""
    return f"{paise_to_decimal_inr(paise):.2f}"


def _group_indian_digits(digits: str) -> str:
    """Apply Indian numbering system grouping (3 trailing digits, then pairs of 2)."""
    if len(digits) <= 3:
        return digits
    last_three = digits[-3:]
    rest = digits[:-3]
    groups: list[str] = []
    while len(rest) > 2:
        groups.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        groups.append(rest)
    groups.reverse()
    return ",".join(groups) + "," + last_three


def format_inr(paise: int, *, include_paise: bool = True, include_symbol: bool = True) -> str:
    """Format integer paise using Indian comma grouping (e.g., ₹1,25,000.00)."""
    dec = paise_to_decimal_inr(paise)
    sign = "-" if dec < 0 else ""
    abs_dec = abs(dec)
    if include_paise:
        integer_part, frac_part = f"{abs_dec:.2f}".split(".")
        grouped = f"{_group_indian_digits(integer_part)}.{frac_part}"
    else:
        rounded_int = int(abs_dec.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        grouped = _group_indian_digits(str(rounded_int))
    prefix = CURRENCY_SYMBOL if include_symbol else ""
    return f"{sign}{prefix}{grouped}"
