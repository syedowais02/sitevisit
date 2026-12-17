"""Render a confirmed demo visit as a portable iCalendar file."""
from datetime import datetime, timedelta, timezone
import re

from .catalog import HOMES, AGENTS


_UID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,47}")


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Calendar timestamps must include a timezone offset")
    return value.astimezone(timezone.utc)


def _stamp(value: datetime) -> str:
    return value.strftime("%Y%m%dT%H%M%SZ")


def calendar_bytes(
    slot: str, uid: str, sequence: int = 0, now: datetime | None = None, *, home_id=None
) -> bytes:
    """Export a 30-minute visit. Pass an opaque, stable booking UID."""
    if not isinstance(uid, str) or not _UID.fullmatch(uid):
        raise ValueError("Use a short opaque booking identifier for the UID")
    if type(sequence) is not int or not 0 <= sequence <= 2_147_483_647:
        raise ValueError("Calendar sequence must be a nonnegative 32-bit integer")
    start = _as_utc(datetime.fromisoformat(slot))
    stamp = _as_utc(now if now is not None else datetime.now(timezone.utc))
    # All content is ASCII, and each line is at most 75 octets (RFC 5545).
    home = HOMES.get(home_id)
    details = (f"SUMMARY:Demo visit - {home.name}",
               f"LOCATION:{home.name} - {home.meeting}",
               f"DESCRIPTION:Demo only. Meet {AGENTS[home.agent]} in {home.area}.") if home else (
        "SUMMARY:Demo property visit",
        "DESCRIPTION:SiteVisit demo only. No real appointment or invitation.",
    )
    lines = (
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//SiteVisit//Demo Calendar//EN",
        "BEGIN:VEVENT",
        f"UID:{uid}@sitevisit.invalid",
        f"DTSTAMP:{_stamp(stamp)}",
        f"DTSTART:{_stamp(start)}",
        f"DTEND:{_stamp(start + timedelta(minutes=30))}",
        f"SEQUENCE:{sequence}",
        *details,
        "STATUS:CONFIRMED",
        "END:VEVENT",
        "END:VCALENDAR",
    )
    return ("\r\n".join(lines) + "\r\n").encode("ascii")
