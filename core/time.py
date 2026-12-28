import re
from datetime import timedelta

_TOKEN_RE = re.compile(r"(\d+)\s*([a-zA-Z]+)")

_UNITS: dict[str, int] = {
    "s": 1,
    "sec": 1,
    "secs": 1,
    "second": 1,
    "seconds": 1,
    "m": 60,
    "min": 60,
    "mins": 60,
    "minute": 60,
    "minutes": 60,
    "h": 3600,
    "hr": 3600,
    "hrs": 3600,
    "hour": 3600,
    "hours": 3600,
    "d": 86400,
    "day": 86400,
    "days": 86400,
    "w": 604800,
    "wk": 604800,
    "wks": 604800,
    "week": 604800,
    "weeks": 604800,
    "mo": 2592000,
    "mon": 2592000,
    "month": 2592000,
    "months": 2592000,
    "y": 31536000,
    "yr": 31536000,
    "yrs": 31536000,
    "year": 31536000,
    "years": 31536000,
}


def parse_duration(
    raw: str,
    *,
    min_seconds: int = 1,
    max_seconds: int | None = None,
) -> timedelta:
    """Parse flexible compound durations like '10d20m4s', '1w 2h 30min', '45s'."""
    text = raw.strip()
    if not text:
        raise ValueError("Duration cannot be empty (e.g. `10d20m4s`, `2h30m`, `1w`).")

    # Strip optional commas/and separators between tokens
    normalized = re.sub(r"[\s,]+", "", text)
    pos = 0
    total = 0

    for match in _TOKEN_RE.finditer(normalized):
        if match.start() != pos:
            raise ValueError(f"Invalid duration `{raw}` (try e.g. `10d20m4s`, `1h30m`, `2d`).")
        value = int(match.group(1))
        unit = match.group(2).lower()
        if unit not in _UNITS:
            raise ValueError(f"Unknown time unit `{match.group(2)}` in `{raw}`.")
        total += value * _UNITS[unit]
        pos = match.end()

    if pos != len(normalized) or total <= 0:
        raise ValueError(f"Invalid duration `{raw}` (try e.g. `10d20m4s`, `1h30m`, `2d`).")

    if total < min_seconds:
        raise ValueError(f"Duration must be at least `{format_duration(min_seconds)}`.")
    if max_seconds is not None and total > max_seconds:
        raise ValueError(f"Duration cannot exceed `{format_duration(max_seconds)}`.")

    return timedelta(seconds=total)


def format_duration(value: timedelta | int) -> str:
    """Format a duration cleanly, e.g. 10d 20m 4s."""
    seconds = int(value.total_seconds()) if isinstance(value, timedelta) else int(value)
    if seconds <= 0:
        return "0s"

    parts: list[str] = []
    for unit, size in (("y", 31536000), ("w", 604800), ("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        qty, seconds = divmod(seconds, size)
        if qty:
            parts.append(f"{qty}{unit}")
    return " ".join(parts)
