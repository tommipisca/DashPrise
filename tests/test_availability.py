"""Unit tests for availability computation (app/availability.py)."""

from datetime import datetime, time

from app.availability import (
    Availability,
    compute_availability,
    parse_time,
    parse_work_days,
)
from app.models import Role, User


def _user(work_days, start=time(9, 0), end=time(17, 0)):
    return User(
        email="x@y.test", full_name="X", hashed_password="h", role=Role.STAFF,
        work_days=work_days, work_start=start, work_end=end,
    )


def test_available_within_hours_on_workday():
    now = datetime(2026, 8, 19, 10, 30)
    user = _user(str(now.weekday()))  # today counts as a work day
    assert compute_availability(user, now) is Availability.AVAILABLE


def test_off_shift_outside_hours():
    now = datetime(2026, 8, 19, 20, 0)
    user = _user(str(now.weekday()))
    assert compute_availability(user, now) is Availability.OFF_SHIFT


def test_off_shift_on_non_workday():
    now = datetime(2026, 8, 19, 10, 0)
    not_today = str((now.weekday() + 1) % 7)
    user = _user(not_today)
    assert compute_availability(user, now) is Availability.OFF_SHIFT


def test_bounds_are_inclusive():
    now = datetime(2026, 8, 19, 9, 0)  # exactly work_start
    user = _user(str(now.weekday()), start=time(9, 0), end=time(17, 0))
    assert compute_availability(user, now) is Availability.AVAILABLE
    assert compute_availability(user, now.replace(hour=17, minute=0)) is Availability.AVAILABLE


def test_parse_work_days():
    assert parse_work_days("0,1,4") == {0, 1, 4}
    assert parse_work_days("") == set()
    assert parse_work_days(" 2 , 9 , x") == {2}  # ignores out-of-range/junk


def test_parse_time():
    assert parse_time("09:30") == time(9, 30)
    assert parse_time("bad") is None
    assert parse_time("") is None
