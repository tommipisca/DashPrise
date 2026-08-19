"""Leave-request logic: the pure, unit-tested pieces of the leave module.

The DB reads/writes live in routers/leave.py; this module holds the decisions
that are worth testing in isolation — input validation, the "can't review your
own request" guard, and which users an approved leave makes unavailable on a
given date (the hook the employee-status view uses).
"""

from datetime import date

from .models import LeaveStatus, LeaveType

# The roles allowed to review (approve/reject) leave requests. HR is the owner
# of this data; admins are included so a single HR isn't stuck with their own
# requests unreviewable (nobody may review their OWN — see can_review).
_LEAVE_TYPE_VALUES = {t.value for t in LeaveType}


def parse_date(value: str):
    """Parse an ISO 'YYYY-MM-DD' string to a date, or None if it isn't valid."""
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


def validate_leave_request(leave_type: str, start_str: str, end_str: str):
    """Validate a submitted request. Returns (error_keys, start, end): a list of
    translation keys (empty if OK) plus the parsed dates (None when unparseable),
    so the router can persist them without re-parsing."""
    errors = []
    start = parse_date(start_str)
    end = parse_date(end_str)
    if start is None or end is None:
        errors.append("leave.error_dates_required")
    elif end < start:
        errors.append("leave.error_date_order")
    if leave_type not in _LEAVE_TYPE_VALUES:
        errors.append("leave.error_type_invalid")
    return errors, start, end


def can_review(reviewer, request) -> bool:
    """A reviewer (HR or admin) may act on any request except their OWN — the
    conflict-of-interest guard. Role is checked at the route (require_role); this
    is purely the self-review rule, so it stays role-agnostic."""
    return reviewer.id != request.user_id


def approved_user_ids_on(on_date: date, requests) -> set:
    """The set of user_ids whose APPROVED leave covers `on_date` (inclusive) —
    used by the employee-status view to mark those people 'on leave' regardless
    of their weekly schedule."""
    return {
        r.user_id
        for r in requests
        if r.status == LeaveStatus.APPROVED and r.start_date <= on_date <= r.end_date
    }
