"""Shared HTTP cooldown for hourly RSS batches and discovery."""

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime


def cooldown(response):
    default = 86400 if response.status_code in (401, 403, 404, 410, 451) else 3600
    raw = response.headers.get("retry-after", "")
    if raw.isascii() and raw.isdigit() and len(raw) <= 12:
        return max(default, int(raw))
    try:
        return max(
            default, int((parsedate_to_datetime(raw) - datetime.now(UTC)).total_seconds()) + 1
        )
    except (ValueError, TypeError, OverflowError):
        return default
