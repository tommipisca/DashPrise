"""Unit tests for the leave calendar's pure logic (app/calendar_view.py)."""

from datetime import date
from types import SimpleNamespace

import pytest

from app.calendar_view import (
    calendar_context,
    entries_by_date,
    for_calendar,
    month_grid,
    month_window,
    normalize_month,
    shift_month,
)
from app.models import LeaveStatus, LeaveType


def _req(id, user_id, name="Someone", status=LeaveStatus.APPROVED,
         start="2026-08-10", end="2026-08-12", leave_type=LeaveType.VACATION):
    return SimpleNamespace(
        id=id, user_id=user_id, user_name=name, status=status, leave_type=leave_type,
        start_date=date.fromisoformat(start), end_date=date.fromisoformat(end),
    )


# --- month_grid ------------------------------------------------------------

def test_month_grid_starts_on_monday_and_ends_on_sunday():
    weeks = month_grid(2026, 8)
    assert all(len(w) == 7 for w in weeks)
    assert weeks[0][0].date.weekday() == 0
    assert weeks[-1][-1].date.weekday() == 6


def test_month_grid_covers_every_day_of_the_month_exactly_once():
    days = [d for w in month_grid(2026, 8) for d in w if d.in_month]
    assert [d.date.day for d in days] == list(range(1, 32))
    assert all(d.date.month == 8 for d in days)


def test_month_grid_pads_with_adjacent_days_marked_out_of_month():
    weeks = month_grid(2026, 8)  # 1 Aug 2026 is a Saturday
    first_week = weeks[0]
    assert [d.in_month for d in first_week[:5]] == [False] * 5
    assert first_week[0].date == date(2026, 7, 27)
    assert first_week[5].date == date(2026, 8, 1)


def test_month_grid_leap_february():
    days = [d for w in month_grid(2024, 2) for d in w if d.in_month]
    assert len(days) == 29


def test_month_grid_non_leap_february():
    days = [d for w in month_grid(2026, 2) for d in w if d.in_month]
    assert len(days) == 28


def test_month_grid_is_contiguous():
    days = [d.date for w in month_grid(2026, 1) for d in w]
    assert all((b - a).days == 1 for a, b in zip(days, days[1:]))


# --- shift_month / normalize_month ----------------------------------------

def test_shift_month_forward_and_back():
    assert shift_month(2026, 8, 1) == (2026, 9)
    assert shift_month(2026, 8, -1) == (2026, 7)


def test_shift_month_wraps_year():
    assert shift_month(2026, 12, 1) == (2027, 1)
    assert shift_month(2026, 1, -1) == (2025, 12)


def test_normalize_month_accepts_valid_values():
    assert normalize_month(2026, 8, date(2026, 3, 4)) == (2026, 8)


@pytest.mark.parametrize("year,month", [
    (None, None), (2026, 0), (2026, 13), (2026, None), (None, 8), (1000, 8), (99999, 8),
])
def test_normalize_month_falls_back_to_today_on_bad_input(year, month):
    assert normalize_month(year, month, date(2026, 3, 4)) == (2026, 3)


# --- for_calendar -----------------------------------------------------------

def test_for_calendar_keeps_approved_and_pending():
    rows = [_req(1, 1, status=LeaveStatus.APPROVED), _req(2, 1, status=LeaveStatus.PENDING)]
    assert [r.id for r in for_calendar(rows)] == [1, 2]


def test_for_calendar_drops_rejected():
    # A rejected request isn't an absence, so it never paints on any calendar
    # (it stays visible in the list views).
    rows = [_req(1, 1, status=LeaveStatus.REJECTED), _req(2, 1, status=LeaveStatus.APPROVED)]
    assert [r.id for r in for_calendar(rows)] == [2]


# --- month_window / calendar_context ---------------------------------------

def test_month_window_returns_normalized_month_and_its_bounds():
    year, month, weeks, first, last = month_window("2026", "8", date(2026, 3, 4))
    assert (year, month) == (2026, 8)
    assert first == weeks[0][0].date and last == weeks[-1][-1].date
    assert first <= date(2026, 8, 1) and last >= date(2026, 8, 31)


def test_month_window_falls_back_on_bad_params():
    year, month, *_ = month_window("", None, date(2026, 3, 4))
    assert (year, month) == (2026, 3)


def _context(rows, **kw):
    year, month, weeks, first, last = month_window(2026, 8, date(2026, 8, 19))
    params = dict(year=year, month=month, weeks=weeks, first=first, last=last,
                  rows=rows, today=date(2026, 8, 19), viewer_id=1,
                  base="/dashboard/leave", label="type")
    params.update(kw)
    return calendar_context(**params)


def test_calendar_context_filters_rejected_and_keys_by_day():
    rows = [_req(1, 1, start="2026-08-10", end="2026-08-10"),
            _req(2, 1, status=LeaveStatus.REJECTED, start="2026-08-11", end="2026-08-11")]
    ctx = _context(rows)
    assert date(2026, 8, 10) in ctx["cal_entries"]
    assert date(2026, 8, 11) not in ctx["cal_entries"]


def test_calendar_context_carries_navigation_and_base():
    ctx = _context([])
    assert ctx["cal_prev"] == (2026, 7) and ctx["cal_next"] == (2026, 9)
    assert ctx["cal_base"] == "/dashboard/leave"
    assert ctx["cal_label"] == "type"


def test_calendar_context_flags_what_the_legend_must_explain():
    # The legend is data-driven: it only names states actually on screen, so a
    # calendar with nothing pending doesn't carry a lone "Pending" entry.
    ctx = _context([_req(1, 1, status=LeaveStatus.APPROVED, start="2026-08-10", end="2026-08-10")])
    assert ctx["cal_has_own"] is True and ctx["cal_has_pending"] is False

    ctx = _context([_req(1, 2, name="Anna", status=LeaveStatus.PENDING,
                         start="2026-08-10", end="2026-08-10")])
    assert ctx["cal_has_own"] is False and ctx["cal_has_pending"] is True


def test_calendar_context_flags_are_false_when_empty():
    ctx = _context([])
    assert ctx["cal_has_own"] is False and ctx["cal_has_pending"] is False


def test_calendar_context_ignores_entries_outside_the_grid_for_its_flags():
    # A pending request in another month must not light up this month's legend.
    ctx = _context([_req(1, 1, status=LeaveStatus.PENDING,
                         start="2026-12-01", end="2026-12-02")])
    assert ctx["cal_has_pending"] is False


def test_calendar_context_carries_the_weekday_header_keys():
    assert len(_context([])["cal_weekday_keys"]) == 7


def test_calendar_context_rejects_an_unknown_label_mode():
    with pytest.raises(ValueError):
        _context([], label="colour")


# --- entries_by_date -------------------------------------------------------

def test_entries_span_every_day_of_the_request_inclusive():
    rows = [_req(1, 1, start="2026-08-10", end="2026-08-12")]
    by_day = entries_by_date(rows, date(2026, 8, 1), date(2026, 8, 31), viewer_id=1)
    assert sorted(by_day) == [date(2026, 8, 10), date(2026, 8, 11), date(2026, 8, 12)]


def test_entries_are_clipped_to_the_window():
    rows = [_req(1, 1, start="2026-07-28", end="2026-09-03")]
    by_day = entries_by_date(rows, date(2026, 8, 1), date(2026, 8, 5), viewer_id=1)
    assert min(by_day) == date(2026, 8, 1) and max(by_day) == date(2026, 8, 5)


def test_requests_outside_the_window_are_dropped():
    rows = [_req(1, 1, start="2026-06-01", end="2026-06-05")]
    assert entries_by_date(rows, date(2026, 8, 1), date(2026, 8, 31), viewer_id=1) == {}


def test_entries_flag_the_viewers_own_and_sort_them_first():
    rows = [
        _req(1, 2, name="Anna", start="2026-08-10", end="2026-08-10"),
        _req(2, 1, name="Zeno", start="2026-08-10", end="2026-08-10"),
    ]
    day = entries_by_date(rows, date(2026, 8, 1), date(2026, 8, 31), viewer_id=1)[date(2026, 8, 10)]
    assert [(e.request.id, e.is_own) for e in day] == [(2, True), (1, False)]


def test_other_peoples_entries_sort_by_name():
    rows = [
        _req(1, 3, name="Zeno", start="2026-08-10", end="2026-08-10"),
        _req(2, 2, name="Anna", start="2026-08-10", end="2026-08-10"),
    ]
    day = entries_by_date(rows, date(2026, 8, 1), date(2026, 8, 31), viewer_id=1)[date(2026, 8, 10)]
    assert [e.request.user_name for e in day] == ["Anna", "Zeno"]
