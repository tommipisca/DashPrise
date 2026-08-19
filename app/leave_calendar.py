"""Database glue for the leave calendars.

app/calendar_view.py is deliberately DB-free (pure, unit-tested); the routes
need one shared place that turns a month plus a scope into a ready template
context. That is this module — imported by routers/leave.py ("My leave",
"Leave management") and routers/dashboard.py (an employee's detail), so no
router has to import another router.
"""

from sqlmodel import Session, select

from .availability import now_in_company_tz
from .calendar_view import calendar_context, month_window
from .models import LeaveRequest

# The ?view= value that selects the calendar; anything else means the list.
CALENDAR_VIEW = "calendar"
LIST_VIEW = "list"


def resolve_view(view: str) -> str:
    """Normalise an untrusted ?view= parameter to one of the two views."""
    return CALENDAR_VIEW if view == CALENDAR_VIEW else LIST_VIEW


def build_calendar(session: Session, *, year, month, viewer_id, base, label,
                   only_user_id=None) -> dict:
    """Assemble a month calendar from the leave table.

    `only_user_id` is the scope: pass a user id to show just that person's
    absences, or None for everybody's. Every caller passes it deliberately —
    that is what keeps "My leave" personal while "Leave management" is global.
    """
    today = now_in_company_tz().date()
    year, month, weeks, first, last = month_window(year, month, today)
    # The grid reaches into the neighbouring months, so fetch every request
    # OVERLAPPING the window, not only those starting inside the month.
    query = select(LeaveRequest).where(
        LeaveRequest.start_date <= last, LeaveRequest.end_date >= first
    )
    if only_user_id is not None:
        query = query.where(LeaveRequest.user_id == only_user_id)
    return calendar_context(
        year=year, month=month, weeks=weeks, first=first, last=last,
        rows=session.exec(query).all(), today=today,
        viewer_id=viewer_id, base=base, label=label,
    )
