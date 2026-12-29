# Copyright (C) 2026 Rohan Vitthal Kadam
# SPDX-License-Identifier: AGPL-3.0-only

"""Timezone and calendar boundary utilities locked to Asia/Kolkata (IST)."""

from __future__ import annotations

import calendar
import os
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

IST_TZ = ZoneInfo("Asia/Kolkata")


def current_ist_now(clock: datetime | None = None) -> datetime:
    """Return current datetime in Asia/Kolkata, optionally anchored to a test clock.

    When FINPILOT_TEST_MODE=1 and FINPILOT_SYNTHETIC_CLOCK is set to an ISO timestamp
    or date, evaluations/tests get a deterministic clock without affecting production.
    """
    if clock is None:
        if os.environ.get("FINPILOT_TEST_MODE") == "1":
            raw_clock = os.environ.get("FINPILOT_SYNTHETIC_CLOCK", "").strip()
            if raw_clock:
                if len(raw_clock) == 10:
                    d = date.fromisoformat(raw_clock)
                    return datetime.combine(d, time(12, 0), tzinfo=IST_TZ)
                parsed = datetime.fromisoformat(raw_clock)
                return parsed.replace(tzinfo=IST_TZ) if parsed.tzinfo is None else parsed.astimezone(IST_TZ)
        return datetime.now(tz=IST_TZ)
    if clock.tzinfo is None:
        return clock.replace(tzinfo=IST_TZ)
    return clock.astimezone(IST_TZ)


def current_ist_date(clock: datetime | None = None) -> date:
    """Return today's date in Asia/Kolkata."""
    return current_ist_now(clock).date()


def to_ist_datetime(value: datetime | date) -> datetime:
    """Convert a date or datetime to an aware Asia/Kolkata datetime."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=IST_TZ)
        return value.astimezone(IST_TZ)
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=IST_TZ)
    raise TypeError(f"Expected date or datetime, got {type(value).__name__}")


def parse_iso_date(raw: str) -> date:
    """Parse an ISO-8601 date string (YYYY-MM-DD)."""
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid ISO date {raw!r}; expected YYYY-MM-DD.") from exc


def parse_month_string(month_str: str) -> tuple[int, int]:
    """Parse 'YYYY-MM' into (year, month) with strict bounds validation."""
    cleaned = month_str.strip()
    parts = cleaned.split("-")
    if len(parts) != 2 or len(parts[0]) != 4 or len(parts[1]) != 2:
        raise ValueError(f"Invalid month format {month_str!r}; expected YYYY-MM.")
    try:
        year = int(parts[0])
        month = int(parts[1])
    except ValueError as exc:
        raise ValueError(f"Invalid month digits in {month_str!r}.") from exc
    if not (2000 <= year <= 2100) or not (1 <= month <= 12):
        raise ValueError(f"Year/month out of valid range in {month_str!r}.")
    return year, month


def days_in_month(year: int, month: int) -> int:
    """Return exact calendar day count for (year, month), handling leap years."""
    if not (1 <= month <= 12):
        raise ValueError(f"Month must be 1..12, got {month}.")
    return calendar.monthrange(year, month)[1]


def calendar_month_bounds(year: int, month: int) -> tuple[date, date]:
    """Return [start_inclusive, end_exclusive) dates for a calendar month in IST."""
    if not (1 <= month <= 12):
        raise ValueError(f"Month must be 1..12, got {month}.")
    start = date(year, month, 1)
    if month == 12:
        end_exclusive = date(year + 1, 1, 1)
    else:
        end_exclusive = date(year, month + 1, 1)
    return start, end_exclusive


def date_range_inclusive_to_exclusive(start_date: date, end_date_inclusive: date) -> tuple[date, date]:
    """Convert inclusive [start_date, end_date_inclusive] to [start_date, end_exclusive)."""
    if end_date_inclusive < start_date:
        raise ValueError("end_date cannot be earlier than start_date.")
    return start_date, end_date_inclusive + timedelta(days=1)
