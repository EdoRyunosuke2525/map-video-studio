"""Publish-time scheduling for YouTube uploads (long-form main video + 1-2 Shorts).

All times are computed in JST (``Asia/Tokyo`` = fixed ``+09:00``, Japan has no DST) and emitted as
RFC 3339 strings with an explicit offset (``2026-12-05T18:00:00+09:00``), which is what the
YouTube Data API v3 ``status.publishAt`` field expects.

Rules (defaults, all overridable in ``config/pipeline.yaml`` → ``youtube_upload.schedule``):

* main video: 18:00 JST. Without an explicit date the first day whose 18:00 slot is at least
  ``min_lead_minutes`` in the future *and* not already taken by another run's main video in the
  publish ledgers is chosen (``max_main_per_day``).
* two Shorts: short #1 the same day 19:00, short #2 the next day 12:00.
* one Short: ``single_short_slot`` (default same day 19:00).
* guards: every Short is at least ``min_gap_after_main_minutes`` after the main video, Shorts are
  strictly ordered with ``min_gap_between_shorts_minutes`` between them, and every slot is at least
  ``min_lead_minutes`` in the future (past slots roll forward day by day, keeping the time).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable

JST = timezone(timedelta(hours=9), name="JST")

DEFAULT_SCHEDULE: dict[str, Any] = {
    "main_time": "18:00",
    "shorts_slots": [
        {"day_offset": 0, "time": "19:00"},
        {"day_offset": 1, "time": "12:00"},
    ],
    "single_short_slot": {"day_offset": 0, "time": "19:00"},
    "min_lead_minutes": 60,
    "min_gap_after_main_minutes": 60,
    "min_gap_between_shorts_minutes": 120,
    "max_main_per_day": 1,
    "start_date": "",
    "search_days": 60,
}

_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
_DATE_RE = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$")


def schedule_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(DEFAULT_SCHEDULE)
    for key, value in (raw or {}).items():
        if value is not None:
            merged[key] = value
    return merged


def parse_hhmm(value: str) -> time:
    m = _TIME_RE.match(str(value).strip())
    if not m:
        raise ValueError(f"Invalid time '{value}' (expected HH:MM)")
    hh, mm = int(m.group(1)), int(m.group(2))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError(f"Invalid time '{value}' (expected HH:MM, 00:00-23:59)")
    return time(hh, mm)


def parse_date(value: str) -> date:
    m = _DATE_RE.match(str(value).strip())
    if not m:
        raise ValueError(f"Invalid date '{value}' (expected YYYY-MM-DD)")
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))


def to_rfc3339(dt: datetime) -> str:
    """RFC 3339 in JST with an explicit +09:00 offset (seconds precision)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=JST)
    return dt.astimezone(JST).replace(microsecond=0).isoformat()


def parse_publish_at(value: str, *, default_time: time) -> tuple[date | None, time | None, datetime | None]:
    """Parse a user-supplied ``--publish-at`` value.

    Accepted forms: ``YYYY-MM-DD`` (default time), ``HH:MM`` (date auto-picked),
    ``YYYY-MM-DD HH:MM`` / ``YYYY-MM-DDTHH:MM[:SS]`` (JST), or a full ISO 8601 timestamp with
    offset (converted to JST). Returns ``(date, time, absolute_datetime)``; for date/time-only forms
    the missing part is ``None`` and ``absolute_datetime`` is ``None``.
    """
    text = str(value).strip()
    if not text:
        return None, None, None
    if _TIME_RE.match(text):
        return None, parse_hhmm(text), None
    if _DATE_RE.match(text):
        return parse_date(text), default_time, None
    norm = text.replace(" ", "T", 1).replace("/", "-")
    if norm.endswith("Z"):
        norm = norm[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise ValueError(
            f"Invalid --publish-at '{value}'. Use YYYY-MM-DD, HH:MM, 'YYYY-MM-DD HH:MM' (JST) or ISO 8601."
        ) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=JST)
    dt = dt.astimezone(JST)
    return dt.date(), dt.timetz().replace(tzinfo=None), dt


def _at(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=JST)


@dataclass
class SchedulePlan:
    main_publish_at: datetime | None
    shorts_publish_at: list[datetime]
    notes: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "main_publish_at": to_rfc3339(self.main_publish_at) if self.main_publish_at else None,
            "shorts_publish_at": [to_rfc3339(dt) for dt in self.shorts_publish_at],
            "notes": list(self.notes),
        }


def _taken_main_dates(ledger_main_times: Iterable[str]) -> dict[date, int]:
    counts: dict[date, int] = {}
    for text in ledger_main_times:
        try:
            dt = datetime.fromisoformat(str(text).replace("Z", "+00:00")).astimezone(JST)
        except ValueError:
            continue
        counts[dt.date()] = counts.get(dt.date(), 0) + 1
    return counts


def pick_main_publish_at(
    settings: dict[str, Any],
    *,
    now: datetime,
    publish_at: str | None = None,
    date_override: str | None = None,
    time_override: str | None = None,
    taken_main_times: Iterable[str] = (),
) -> tuple[datetime, list[str]]:
    """Resolve the main video's publish time (JST)."""
    notes: list[str] = []
    now = now.astimezone(JST)
    lead = timedelta(minutes=float(settings.get("min_lead_minutes", 60)))
    main_time = parse_hhmm(str(settings.get("main_time", "18:00")))

    fixed_date: date | None = None
    fixed_time: time | None = None
    if publish_at:
        d, t, absolute = parse_publish_at(publish_at, default_time=main_time)
        if absolute is not None:
            if absolute < now + lead:
                raise ValueError(
                    f"--publish-at {to_rfc3339(absolute)} is not at least {int(lead.total_seconds() // 60)} min in the future."
                )
            return absolute, ["explicit publish_at"]
        fixed_date, fixed_time = d, t
    if date_override:
        fixed_date = parse_date(date_override)
    if time_override:
        fixed_time = parse_hhmm(time_override)
    slot_time = fixed_time or main_time

    if fixed_date is not None:
        dt = _at(fixed_date, slot_time)
        if dt < now + lead:
            raise ValueError(f"Requested publish time {to_rfc3339(dt)} is in the past or too close to now.")
        notes.append("explicit date")
        return dt, notes

    taken = _taken_main_dates(taken_main_times)
    max_per_day = max(1, int(settings.get("max_main_per_day", 1)))
    start = now.date()
    if settings.get("start_date"):
        start = max(start, parse_date(str(settings["start_date"])))
    for offset in range(int(settings.get("search_days", 60)) + 1):
        d = start + timedelta(days=offset)
        dt = _at(d, slot_time)
        if dt < now + lead:
            continue
        if taken.get(d, 0) >= max_per_day:
            notes.append(f"{d.isoformat()} already has a scheduled main video; skipped")
            continue
        notes.append(f"auto-scheduled main video at {slot_time.strftime('%H:%M')} JST")
        return dt, notes
    raise ValueError("No free publish date found within youtube_upload.schedule.search_days.")


def plan_shorts_publish_at(
    settings: dict[str, Any],
    main_publish_at: datetime,
    count: int,
    *,
    now: datetime,
) -> tuple[list[datetime], list[str]]:
    """Shorts slots relative to the main video's publish day (with ordering guards)."""
    notes: list[str] = []
    if count <= 0:
        return [], notes
    main_local = main_publish_at.astimezone(JST)
    now = now.astimezone(JST)
    lead = timedelta(minutes=float(settings.get("min_lead_minutes", 60)))
    gap_main = timedelta(minutes=float(settings.get("min_gap_after_main_minutes", 60)))
    gap_shorts = timedelta(minutes=float(settings.get("min_gap_between_shorts_minutes", 120)))

    if count == 1:
        slots = [settings.get("single_short_slot") or DEFAULT_SCHEDULE["single_short_slot"]]
    else:
        slots = list(settings.get("shorts_slots") or DEFAULT_SCHEDULE["shorts_slots"])
        while len(slots) < count:
            last = slots[-1]
            slots.append({"day_offset": int(last.get("day_offset", 0)) + 1, "time": last.get("time", "12:00")})
        slots = slots[:count]

    out: list[datetime] = []
    floor = main_local + gap_main
    for idx, slot in enumerate(slots, start=1):
        dt = _at(main_local.date() + timedelta(days=int(slot.get("day_offset", 0))), parse_hhmm(str(slot.get("time", "19:00"))))
        # Past slots (e.g. Shorts added to an already-published main video) keep their time of
        # day and roll forward day by day; only then is the ordering guard applied.
        rolled = False
        while dt < now + lead:
            dt += timedelta(days=1)
            rolled = True
        if rolled:
            notes.append(f"short #{idx}: original slot already passed; rolled forward to {to_rfc3339(dt)}")
        if dt < floor:
            notes.append(
                f"short #{idx}: slot {to_rfc3339(dt)} would not follow the previous upload; moved to {to_rfc3339(floor)}"
            )
            dt = floor
        out.append(dt)
        floor = dt + gap_shorts
    return out, notes


def build_schedule(
    settings: dict[str, Any],
    *,
    now: datetime,
    shorts_count: int,
    publish_at: str | None = None,
    date_override: str | None = None,
    time_override: str | None = None,
    taken_main_times: Iterable[str] = (),
    existing_main_publish_at: str | None = None,
) -> SchedulePlan:
    """Full plan. ``existing_main_publish_at`` (already uploaded main) pins the main slot."""
    notes: list[str] = []
    if existing_main_publish_at:
        main_dt = datetime.fromisoformat(existing_main_publish_at.replace("Z", "+00:00")).astimezone(JST)
        notes.append("main video already scheduled/uploaded; Shorts follow its publish day")
    else:
        main_dt, main_notes = pick_main_publish_at(
            settings,
            now=now,
            publish_at=publish_at,
            date_override=date_override,
            time_override=time_override,
            taken_main_times=taken_main_times,
        )
        notes.extend(main_notes)
    shorts, short_notes = plan_shorts_publish_at(settings, main_dt, shorts_count, now=now)
    notes.extend(short_notes)
    return SchedulePlan(main_publish_at=main_dt, shorts_publish_at=shorts, notes=notes)
