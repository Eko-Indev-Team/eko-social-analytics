"""Agent schedules: a small, readable cron-like syntax (IST wall clock for daily/weekly).

    every 15m | every 2h | every 1d
    daily 08:00
    weekly mon 08:00          (also several days: "weekly mon,thu 09:30")

``is_due(schedule, last_run_at, now)`` is checked by the 5-minute ``nadia.agents.tick``; a daily/weekly agent runs on
the first tick at or after its time, once per slot.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from app.services.common import IST

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_EVERY = re.compile(r"^every\s+(\d+)\s*([mhd])$")
_DAILY = re.compile(r"^daily\s+(\d{1,2}):(\d{2})$")
_WEEKLY = re.compile(r"^weekly\s+([a-z,]+)\s+(\d{1,2}):(\d{2})$")


class ScheduleError(ValueError):
    pass


def validate(schedule: str | None) -> str | None:
    if schedule is None or not schedule.strip():
        return None
    text = " ".join(schedule.strip().lower().split())
    if m := _EVERY.match(text):
        amount, unit = int(m.group(1)), m.group(2)
        minutes = amount * {"m": 1, "h": 60, "d": 1440}[unit]
        if minutes < 5:
            raise ScheduleError("The shortest schedule is every 5 minutes.")
        return text
    if m := _DAILY.match(text):
        _check_time(int(m.group(1)), int(m.group(2)))
        return text
    if m := _WEEKLY.match(text):
        if any(d not in DAYS for d in m.group(1).split(",")):
            raise ScheduleError("Use mon, tue, wed, thu, fri, sat or sun.")
        _check_time(int(m.group(2)), int(m.group(3)))
        return text
    raise ScheduleError('Use "every 15m", "every 1h", "daily 08:00" or "weekly mon 08:00".')


def _check_time(hour: int, minute: int) -> None:
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ScheduleError("Times are HH:MM (24-hour, IST).")


def _last_slot(text: str, now: datetime) -> datetime | None:
    """The most recent scheduled instant at or before ``now`` (daily / weekly)."""
    local = now.astimezone(IST)
    if m := _DAILY.match(text):
        slot = local.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        return slot if slot <= local else slot - timedelta(days=1)
    if m := _WEEKLY.match(text):
        wanted = {DAYS.index(d) for d in m.group(1).split(",")}
        base = local.replace(hour=int(m.group(2)), minute=int(m.group(3)), second=0, microsecond=0)
        for back in range(0, 8):
            slot = base - timedelta(days=back)
            if slot.weekday() in wanted and slot <= local:
                return slot
    return None


def is_due(schedule: str | None, last_run_at: datetime | None, now: datetime) -> bool:
    if not schedule:
        return False
    text = validate(schedule)
    assert text is not None
    if m := _EVERY.match(text):
        interval = timedelta(minutes=int(m.group(1)) * {"m": 1, "h": 60, "d": 1440}[m.group(2)])
        # 10% slack so a 15-minute agent on a 5-minute tick does not drift to every 20 minutes.
        return last_run_at is None or now - last_run_at >= interval * 0.9
    slot = _last_slot(text, now)
    return slot is not None and (last_run_at is None or last_run_at < slot)
