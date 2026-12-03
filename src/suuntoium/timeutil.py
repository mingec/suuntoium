"""Flexible timestamp and relative-window parsing utilities."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone


def parse_time_bound(expr: str | None, *, ref: datetime | None = None) -> int:
    """Convert a human-friendly time expression into Unix epoch milliseconds.

    Empty/None returns 0 (no lower bound / full history).
    Supported forms:
      - Unix milliseconds (13+ digits) or seconds (10 digits)
      - Relative durations: 30m, 24h, 7d, 4w
      - Keywords: today, yesterday, last-week, last-month, last-year
      - ISO dates/timestamps: YYYY-MM-DD, YYYY-MM-DDTHH:MM:SSZ
    """
    if not expr or not expr.strip():
        return 0

    text = expr.strip()
    now = ref or datetime.now(timezone.utc)

    if text.isdigit():
        val = int(text)
        return val * 1000 if val < 10_000_000_000 else val

    lower = text.lower()
    if lower == "today":
        midnight = now.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        return int(midnight.timestamp() * 1000)
    if lower == "yesterday":
        yday = (now.astimezone() - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return int(yday.timestamp() * 1000)
    if lower == "last-week":
        return int((now - timedelta(days=7)).timestamp() * 1000)
    if lower == "last-month":
        return int((now - timedelta(days=30)).timestamp() * 1000)
    if lower == "last-year":
        return int((now - timedelta(days=365)).timestamp() * 1000)

    rel = re.fullmatch(r"(\d+)\s*([smhdw])", lower)
    if rel:
        qty = int(rel.group(1))
        unit = rel.group(2)
        offsets = {
            "s": timedelta(seconds=qty),
            "m": timedelta(minutes=qty),
            "h": timedelta(hours=qty),
            "d": timedelta(days=qty),
            "w": timedelta(weeks=qty),
        }
        return int((now - offsets[unit]).timestamp() * 1000)

    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        dt = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)

    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except ValueError as exc:
        raise ValueError(
            f"Unrecognized time expression {text!r}. Try '7d', '30d', '2026-01-01', 'today', or unix ms."
        ) from exc


def format_duration_hms(seconds: float | None) -> str:
    total = int(round(seconds or 0))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours}h{minutes:02d}m{secs:02d}s" if hours else f"{minutes}m{secs:02d}s"


def format_local_dt(epoch_ms_val: int | None) -> str:
    if not epoch_ms_val:
        return "unknown"
    return datetime.fromtimestamp(epoch_ms_val / 1000.0).strftime("%Y-%m-%d %H:%M")
