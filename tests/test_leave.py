"""Unit tests for the leave-request pure logic (app/leave.py)."""

from datetime import date
from types import SimpleNamespace

from app.leave import (
    approved_user_ids_on,
    can_review,
    parse_date,
    validate_leave_request,
)
from app.models import LeaveStatus


def _req(user_id, status=LeaveStatus.APPROVED, start="2026-08-10", end="2026-08-20"):
    return SimpleNamespace(
        user_id=user_id, status=status,
        start_date=date.fromisoformat(start), end_date=date.fromisoformat(end),
    )


def test_parse_date_valid_and_invalid():
    assert parse_date("2026-08-18") == date(2026, 8, 18)
    assert parse_date("nonsense") is None
    assert parse_date("") is None


def test_validate_ok():
    errors, start, end = validate_leave_request("vacation", "2026-08-10", "2026-08-12")
    assert errors == []
    assert start == date(2026, 8, 10) and end == date(2026, 8, 12)


def test_validate_same_day_is_ok():
    errors, _, _ = validate_leave_request("sick", "2026-08-10", "2026-08-10")
    assert errors == []


def test_validate_end_before_start():
    errors, _, _ = validate_leave_request("vacation", "2026-08-12", "2026-08-10")
    assert "leave.error_date_order" in errors


def test_validate_missing_dates():
    errors, _, _ = validate_leave_request("vacation", "", "bad")
    assert "leave.error_dates_required" in errors


def test_validate_bad_type():
    errors, _, _ = validate_leave_request("holiday", "2026-08-10", "2026-08-12")
    assert "leave.error_type_invalid" in errors


def test_can_review_blocks_self():
    reviewer = SimpleNamespace(id=7)
    assert can_review(reviewer, _req(user_id=9)) is True
    assert can_review(reviewer, _req(user_id=7)) is False


def test_approved_user_ids_on_covers_range_inclusive():
    reqs = [
        _req(1, start="2026-08-10", end="2026-08-20"),           # covers 18th
        _req(2, start="2026-08-01", end="2026-08-05"),           # doesn't
        _req(3, status=LeaveStatus.PENDING,                       # approved-only
              start="2026-08-10", end="2026-08-20"),
        _req(4, start="2026-08-18", end="2026-08-18"),           # single day, inclusive
    ]
    ids = approved_user_ids_on(date(2026, 8, 18), reqs)
    assert ids == {1, 4}
