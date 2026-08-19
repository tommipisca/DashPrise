"""Employee availability, computed from each user's work schedule.

The manager's "employee status" view derives a user's *current* availability
from their weekly schedule (User.work_days / work_start / work_end) and the
current time in the company timezone — nothing is stored, it's a pure
function of (schedule, now).

Future: approved leave must also make someone unavailable. compute_availability()
is deliberately the single place that will change when the leave module
exists — a user on leave for `now` returns OFF_SHIFT (or a dedicated state)
regardless of the weekly schedule.
"""

from datetime import datetime, time
from enum import Enum
from zoneinfo import ZoneInfo

# Single company timezone (Italian company). Work hours are interpreted here;
# a real multi-site deployment would move this per-user or per-site.
COMPANY_TZ = ZoneInfo("Europe/Rome")

# Translation keys for weekday labels, indexed by date.weekday() (Mon=0).
WEEKDAY_KEYS = [
    "weekday.mon", "weekday.tue", "weekday.wed",
    "weekday.thu", "weekday.fri", "weekday.sat", "weekday.sun",
]


class Availability(str, Enum):
    AVAILABLE = "available"    # on shift right now
    OFF_SHIFT = "off_shift"    # outside working hours / non-working day
    ON_LEAVE = "on_leave"      # approved leave covers today (overrides the schedule)


def parse_work_days(value: str) -> set:
    """The set of weekday numbers (0-6) in a work_days CSV; ignores junk."""
    days = set()
    for part in (value or "").split(","):
        part = part.strip()
        if part.isdigit() and 0 <= int(part) <= 6:
            days.add(int(part))
    return days


def parse_time(value: str):
    """Parse an "HH:MM" string to a time, or None if it isn't valid."""
    try:
        return datetime.strptime((value or "").strip(), "%H:%M").time()
    except ValueError:
        return None


def now_in_company_tz() -> datetime:
    return datetime.now(COMPANY_TZ)


def compute_availability(user, now: datetime = None, on_leave: bool = False) -> Availability:
    """A user's current availability.

    ON_LEAVE when `on_leave` is set (an approved leave covers today — this is the
    single hook the leave module plugs into, and it overrides the schedule);
    otherwise AVAILABLE when `now` falls on a working day and within [work_start,
    work_end] (bounds inclusive), else OFF_SHIFT. `now` defaults to the current
    company-timezone time; tests pass it explicitly. The caller decides
    `on_leave` (e.g. via app/leave.py's approved_user_ids_on), keeping this
    function a pure decision over its inputs.
    """
    if on_leave:
        return Availability.ON_LEAVE
    if now is None:
        now = now_in_company_tz()
    on_workday = now.weekday() in parse_work_days(user.work_days)
    within_hours = user.work_start <= now.time() <= user.work_end
    if on_workday and within_hours:
        return Availability.AVAILABLE
    return Availability.OFF_SHIFT
