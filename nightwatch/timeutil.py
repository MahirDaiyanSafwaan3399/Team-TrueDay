"""Timestamp parsing and Dhaka-clock helpers.

All event times are converted to integer epoch seconds once, at validation.
Dhaka is UTC+06:00 with no DST, so epoch hour buckets line up with Dhaka hours.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

DHAKA = timezone(timedelta(hours=6))

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_ts(value) -> int | None:
    """Return epoch seconds for a valid 'YYYY-MM-DDTHH:MM:SS+HH:MM' string, else None."""
    if not isinstance(value, str) or not _TS_RE.match(value):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return int(dt.timestamp())


def parse_date(value) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.match(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def dhaka_hour(epoch: int) -> int:
    return datetime.fromtimestamp(epoch, DHAKA).hour


def dhaka_date(epoch: int) -> date:
    return datetime.fromtimestamp(epoch, DHAKA).date()


def hour_bucket(epoch: int) -> int:
    """Identifies one Dhaka clock hour (offset is a whole number of hours)."""
    return epoch // 3600
