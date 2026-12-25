"""Small helpers shared by the usage modules: time constants, number coercion, time zones."""

from __future__ import annotations

import datetime as dt


WAKE = 300        # an idle gap this long (seconds) before an answer is a wake-up


HOUR = 3600       # past this the prompt cache is cold and gets written again


SIX_HOURS = 21600


DAY = 86400


UNNAMED = "(unnamed)"


PERIODS = (7, 14, 30)


COLD_KINDS = ("1-6h", "6-24h", ">=24h", "new-session")


def _pos(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 and v == v and v != float("inf")


def _ts(s: str) -> float:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def _msg(d: dict) -> dict:
    m = d.get("message")
    return m if isinstance(m, dict) else {}


def _num(v) -> int:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and 0 <= v < 1e15 else 0


def _int(v) -> int:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 and v == v and v != float("inf") else 0


def parse_tz(spec: str | None):
    """'' or 'local' — the machine's zone; 'UTC'; '+03:00' / '-0530'; else an IANA name (needs zoneinfo)."""
    s = (spec or "").strip()
    if s.lower() in ("", "local"):
        return None
    if s.upper() in ("UTC", "Z"):
        return dt.timezone.utc
    if s[0] in "+-" and s[1:].replace(":", "").isdigit():
        digits = s[1:].replace(":", "")
        h, m = int(digits[:2]), int(digits[2:4] or 0)
        off = dt.timedelta(hours=h, minutes=m)
        return dt.timezone(-off if s[0] == "-" else off)
    try:
        from zoneinfo import ZoneInfo
    except ImportError:
        raise ValueError("IANA zone names need Python 3.9+; available here: local, UTC, +HH:MM (got %r)" % s) from None
    try:
        return ZoneInfo(s)
    except Exception:
        raise ValueError("unknown time zone %r (use local, UTC, +HH:MM or an IANA name)" % s)


def tz_label(spec: str | None, tz) -> str:
    if tz is None:
        return "local"
    return (spec or "").strip() or str(tz)
