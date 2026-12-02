"""Zeitangaben für Menschen und Agenten immer in der Zeitzone der Installation (METR_TIMEZONE, Standard Europe/Berlin).
Die Namen berlin()/BERLIN sind historisch; sie meinen die eingestellte Zeitzone."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .konfig import zeitzone

ZONE = zeitzone()
BERLIN = ZoneInfo(ZONE)


def berlin(dt: datetime | None) -> str | None:
    """ISO-Text in Berliner Zeit (Versatz +01:00/+02:00 ist die lokale Zeit)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BERLIN).isoformat(timespec="seconds")


def berlin_ms(dt: datetime | None) -> str | None:
    """Wie berlin(), mit Millisekunden (z. B. „erstmals gesehen“, damit „neu seit“ genau vergleichbar ist)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BERLIN).isoformat(timespec="milliseconds")
