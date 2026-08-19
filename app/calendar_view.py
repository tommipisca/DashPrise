"""Calendar view logic for the leave module: the pure, unit-tested pieces.

The DB reads and the HTTP glue live in the routers; this module only turns
(year, month) into a Monday-first grid and shapes the rows a route already
fetched. Same split as app/leave.py — decisions worth testing stay out of the
router.

**Scope is the caller's job, deliberately.** Three pages show a calendar and
each one scopes its own query (Tommaso, 2026-08-19):
  * "My leave"            -> only the viewer's own requests;
  * "Leave management"    -> everybody's, HR/admin only;
  * an employee's detail  -> that one employee's, for manager/HR/admin.
Keeping the "whose" in each route's query (rather than a role table here) is
what keeps those three pages from leaking each other's data.

Nothing here touches the database or the request object, so the whole month
view is exercised by tests/test_calendar_view.py without a server.
"""

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import NamedTuple, Optional

from .availability import WEEKDAY_KEYS
from .models import LeaveStatus

# Monday-first, matching the Italian/European convention (and app/availability.py's
# Mon=0..Sun=6 weekday numbering).
_CAL = calendar.Calendar(firstweekday=calendar.MONDAY)

# Statuses that describe an actual absence. A rejected request isn't one, so it
# never appears on any calendar (it stays in the list views).
_CALENDAR_STATUSES = (LeaveStatus.APPROVED, LeaveStatus.PENDING)

# What a chip is labelled with. "name" suits the all-employees calendar; on a
# single person's calendar the name is the same on every chip, so the leave
# TYPE carries the information instead.
LABEL_MODES = ("name", "type")

MIN_YEAR, MAX_YEAR = 1970, 9999


class CalendarDay(NamedTuple):
    """One cell of the month grid. `in_month` is False for the leading/trailing
    days borrowed from the adjacent months to fill the first/last week."""

    date: date
    in_month: bool


@dataclass(frozen=True)
class CalendarEntry:
    """One leave request as it appears on one day of the grid.

    `is_own` drives the visual distinction (your own leave in accent, colleagues'
    in a neutral tone) and the sort order, so the template doesn't need the
    viewer's id.
    """

    request: object
    is_own: bool


def month_grid(year: int, month: int) -> list[list[CalendarDay]]:
    """The month as whole Monday→Sunday weeks, padded with adjacent-month days."""
    first = date(year, month, 1)
    return [
        [CalendarDay(day, day.month == first.month and day.year == first.year)
         for day in week]
        for week in _CAL.monthdatescalendar(year, month)
    ]


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    """The (year, month) `delta` months away, wrapping across year boundaries."""
    index = (year * 12 + (month - 1)) + delta
    return index // 12, index % 12 + 1


def normalize_month(year, month, today: date) -> tuple[int, int]:
    """Coerce untrusted ?year=&month= query params to a real month.

    Anything missing or out of range falls back to `today`'s month rather than
    erroring — a bookmarked or hand-edited URL should still render a calendar.
    """
    try:
        year, month = int(year), int(month)
    except (TypeError, ValueError):
        return today.year, today.month
    if not (MIN_YEAR <= year <= MAX_YEAR) or not (1 <= month <= 12):
        return today.year, today.month
    return year, month


def for_calendar(requests) -> list:
    """The requests that describe an absence: approved or pending, never
    rejected. *Which people's* requests these are is decided by the caller's
    query — see the module docstring."""
    return [r for r in requests if r.status in _CALENDAR_STATUSES]


def entries_by_date(requests, first: date, last: date,
                    viewer_id: Optional[int]) -> dict[date, list[CalendarEntry]]:
    """Map each day in [first, last] to the entries covering it.

    A request spans every day between its start and end (inclusive), clipped to
    the window, so a multi-day absence paints across the whole grid. Days with
    nothing on them are simply absent from the mapping. Within a day the
    viewer's own entries come first, then the others by name (then id, so the
    order is stable when two people share a name).
    """
    by_day: dict[date, list[CalendarEntry]] = {}
    for req in requests:
        start = max(req.start_date, first)
        end = min(req.end_date, last)
        day = start
        while day <= end:
            by_day.setdefault(day, []).append(
                CalendarEntry(request=req, is_own=req.user_id == viewer_id)
            )
            day += timedelta(days=1)
    for entries in by_day.values():
        entries.sort(key=lambda e: (not e.is_own, e.request.user_name, e.request.id or 0))
    return by_day


def month_window(year, month, today: date):
    """Resolve untrusted (year, month) params into the grid and its bounds.

    Returns (year, month, weeks, first, last). Routes need `first`/`last`
    *before* querying, because the grid reaches into the neighbouring months and
    a request overlapping those edges still has to paint.
    """
    year, month = normalize_month(year, month, today)
    weeks = month_grid(year, month)
    return year, month, weeks, weeks[0][0].date, weeks[-1][-1].date


def calendar_context(*, year, month, weeks, first, last, rows, today,
                     viewer_id, base, label) -> dict:
    """The template context for _leave_calendar.html.

    `base` is the page the calendar lives on (its month links point back there),
    so the same partial serves "My leave", "Leave management" and an employee's
    detail page. `label` picks what a chip shows — see LABEL_MODES. The
    `cal_has_*` flags let the template build a legend that only names states
    present on the grid.
    """
    if label not in LABEL_MODES:
        raise ValueError(f"unknown chip label mode: {label!r}")
    entries = entries_by_date(for_calendar(rows), first, last, viewer_id=viewer_id)
    on_grid = [e for day in entries.values() for e in day]
    return {
        "cal_year": year,
        "cal_month": month,
        "cal_weeks": weeks,
        "cal_entries": entries,
        "cal_today": today,
        "cal_weekday_keys": WEEKDAY_KEYS,
        # The legend names only what is actually on this month's grid, so it
        # never explains a state the reader can't see (and disappears entirely
        # when there is nothing to explain).
        "cal_has_own": any(e.is_own for e in on_grid),
        "cal_has_pending": any(
            e.request.status == LeaveStatus.PENDING for e in on_grid
        ),
        "cal_prev": shift_month(year, month, -1),
        "cal_next": shift_month(year, month, 1),
        "cal_base": base,
        "cal_label": label,
    }
