"""Regular US equity sessions. Every instant crossing this boundary must be aware."""

from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

import exchange_calendars as xcals

NEW_YORK = ZoneInfo("America/New_York")
MINUTE_INTERVALS = (1, 2, 3, 5, 6, 10, 15, 30)


def utc(at: datetime) -> datetime:
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")
    return at.astimezone(timezone.utc)


def session_date(at: datetime) -> date:
    """Civil date used for the account's America/New_York daily risk period."""
    return utc(at).astimezone(NEW_YORK).date()


@lru_cache(maxsize=4096)
def bounds(day: date) -> tuple[datetime, datetime] | None:
    # Explicit year coverage also allows archived sessions outside the library default range.
    cal = _calendar(day.year)
    label = day.isoformat()
    if not cal.is_session(label):
        return None
    return cal.session_open(label).to_pydatetime(), cal.session_close(label).to_pydatetime()


@lru_cache(maxsize=8)
def _calendar(year: int):
    return xcals.get_calendar("XNYS", start=f"{year - 1}-12-01", end=f"{year + 1}-01-31")


def is_open(at: datetime) -> bool:
    session = bounds(session_date(at))
    return bool(session and session[0] <= at < session[1])


def session_starts(day: date, minutes: int) -> tuple[datetime, ...]:
    if minutes not in MINUTE_INTERVALS:
        raise ValueError("unsupported regular-session minute interval")
    session = bounds(day)
    if not session:
        return ()
    opening, closing = session
    step = timedelta(minutes=minutes)
    return tuple(opening + n * step for n in range((closing - opening) // step))


def completed_starts(as_of: datetime, minutes: int, count: int) -> tuple[datetime, ...]:
    """Most recent count completed regular-session bars in ascending order."""
    end = utc(as_of)
    if not 1 <= count <= 10000:
        raise ValueError("lookback must be between 1 and 10000 bars")
    day = session_date(end)
    result = []
    step = timedelta(minutes=minutes)
    while len(result) < count:
        result.extend(t for t in reversed(session_starts(day, minutes)) if t + step <= end)
        day -= timedelta(days=1)
    return tuple(reversed(result[:count]))
