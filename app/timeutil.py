"""Times for humans and agents always in the installation's time zone (METR_TIMEZONE, default Europe/Berlin).
The names berlin()/BERLIN are historical; they mean the configured time zone."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .config import timezone

ZONE = timezone()
BERLIN = ZoneInfo(ZONE)


def berlin(dt: datetime | None) -> str | None:
    """ISO text in Berlin time (the offset +01:00/+02:00 is the local time)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BERLIN).isoformat(timespec="seconds")


def berlin_ms(dt: datetime | None) -> str | None:
    """Like berlin(), with milliseconds (e.g. "first seen", so that "new since" is exactly comparable)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BERLIN).isoformat(timespec="milliseconds")
