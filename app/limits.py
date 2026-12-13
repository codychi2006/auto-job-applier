"""Responsible-use limits C sets on Profile: the lowest fit score Queue best jobs may use, and how many
applications may go out in one day before the app stops submitting or queueing by itself."""
from datetime import datetime

from . import db

FLOOR_DEFAULT, CAP_DEFAULT = 60, 25


def _int_setting(key: str, default: int) -> int:
    v = (db.get_setting(key, str(default)) or "").strip()
    return int(v) if v.isdigit() else default


def fit_floor() -> int:
    return _int_setting("fit_floor", FLOOR_DEFAULT)


def daily_cap() -> int:
    """0 means no limit."""
    return _int_setting("daily_cap", CAP_DEFAULT)


def applied_today() -> int:
    """Jobs marked Applied on today's local date, however they were marked."""
    today = datetime.now().astimezone().date()
    n = 0
    with db.db() as c:
        rows = c.execute("SELECT applied_at FROM jobs WHERE applied_at IS NOT NULL").fetchall()
    for (stamp,) in rows:
        try:
            when = datetime.fromisoformat(stamp)
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.astimezone()
        if when.astimezone().date() == today:
            n += 1
    return n


def cap_reached() -> bool:
    cap = daily_cap()
    return cap > 0 and applied_today() >= cap
