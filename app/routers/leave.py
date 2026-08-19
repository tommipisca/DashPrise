"""Leave (ferie) module routes.

Two audiences, one dataset:
  * every logged-in user gets "My leave" (/dashboard/leave) — file a request,
    see their own, cancel a still-pending one;
  * HR and admins get "Leave management" (/dashboard/leave/manage) — approve or
    reject others' requests (never their own — see app/leave.can_review).

Both pages offer a list and a month calendar (?view=calendar[&year=&month=]);
the toggle swaps only the section below. The two calendars are deliberately
scoped differently (Tommaso, 2026-08-19): "My leave" shows the viewer's OWN
absences and nothing else, while the all-employees calendar exists only here in
"Leave management", where the reviewers already see everyone's requests. The
grid itself comes from app/calendar_view.py.

Approved leave covering today feeds the manager's employee-status view via
app/availability.py. The review-lifecycle decisions live in app/leave.py so
they can be unit-tested; this module is the DB + HTTP glue around them.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from ..auth import require_role, require_user
from ..database import get_session
from ..leave import can_review, validate_leave_request
from ..leave_calendar import CALENDAR_VIEW, build_calendar, resolve_view
from ..models import LeaveRequest, LeaveStatus, LeaveType, Role, User
from ..templating import templates

router = APIRouter()

# Who may approve/reject requests. HR owns this data; admins are included so a
# lone HR's own requests can still be reviewed by someone (nobody reviews their
# own — see can_review). Anyone else gets the standard 403 from require_role.
LEAVE_REVIEWERS = (Role.HR, Role.ADMIN)

_LEAVE_TYPES = [t.value for t in LeaveType]


def _my_requests(session: Session, user_id: int):
    return session.exec(
        select(LeaveRequest)
        .where(LeaveRequest.user_id == user_id)
        .order_by(LeaveRequest.created_at.desc(), LeaveRequest.id.desc())
    ).all()


def _leave_context(session: Session, user: User, *,
                   view: str, year, month, errors, form) -> dict:
    """The shared context for my_leave.html — the request form plus whichever
    section (list or calendar) the ?view= param selected."""
    context = {
        "user": user,
        "requests": _my_requests(session, user.id),
        "leave_types": _LEAVE_TYPES,
        "errors": errors,
        "form": form,
        "view": resolve_view(view),
    }
    if context["view"] == CALENDAR_VIEW:
        # Personal by design: "My leave" never shows a colleague's absence.
        context.update(build_calendar(
            session, year=year, month=month, viewer_id=user.id,
            base="/dashboard/leave", label="type", only_user_id=user.id,
        ))
    return context


_EMPTY_FORM = {"leave_type": "vacation", "start_date": "", "end_date": "", "reason": ""}


@router.get("/dashboard/leave")
def my_leave(
    request: Request,
    view: str = "list",
    year: str = "",
    month: str = "",
    session: Session = Depends(get_session),
    user: User = Depends(require_user),
):
    # year/month arrive as raw strings so a hand-edited URL falls back to the
    # current month (normalize_month) instead of returning a 422.
    return templates.TemplateResponse(
        request,
        "my_leave.html",
        _leave_context(session, user, view=view, year=year, month=month,
                       errors=[], form=dict(_EMPTY_FORM)),
    )


@router.post("/dashboard/leave")
def create_leave(
    request: Request,
    leave_type: str = Form("vacation"),
    start_date: str = Form(""),
    end_date: str = Form(""),
    reason: str = Form(""),
    session: Session = Depends(get_session),
    user: User = Depends(require_user),
):
    errors, start, end = validate_leave_request(leave_type, start_date, end_date)
    if errors:
        # Re-render with the submitted values + translated error keys.
        return templates.TemplateResponse(
            request,
            "my_leave.html",
            _leave_context(
                session, user, view="list", year="", month="",
                errors=errors,
                form={
                    "leave_type": leave_type, "start_date": start_date,
                    "end_date": end_date, "reason": reason,
                },
            ),
            status_code=400,
        )

    session.add(LeaveRequest(
        user_id=user.id,
        user_name=user.full_name,
        leave_type=LeaveType(leave_type),
        start_date=start,
        end_date=end,
        reason=reason.strip() or None,
    ))
    session.commit()
    return RedirectResponse(url="/dashboard/leave", status_code=303)


@router.post("/dashboard/leave/{request_id}/cancel")
def cancel_leave(
    request_id: int,
    session: Session = Depends(get_session),
    user: User = Depends(require_user),
):
    # A requester can withdraw their OWN request while it's still pending.
    # Anything else (not theirs, or already reviewed) is a silent no-op.
    leave = session.get(LeaveRequest, request_id)
    if leave is not None and leave.user_id == user.id and leave.status == LeaveStatus.PENDING:
        session.delete(leave)
        session.commit()
    return RedirectResponse(url="/dashboard/leave", status_code=303)


@router.get("/dashboard/leave/manage")
def manage_leave(
    request: Request,
    view: str = "list",
    year: str = "",
    month: str = "",
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*LEAVE_REVIEWERS)),
):
    rows = session.exec(select(LeaveRequest)).all()
    # Pending first (they need action), then newest first within each group.
    rows.sort(key=lambda r: (r.status != LeaveStatus.PENDING, -(r.id or 0)))
    context = {
        "user": user,
        "requests": rows,
        "view": resolve_view(view),
    }
    if context["view"] == CALENDAR_VIEW:
        # The ONE place everybody's absences are shown side by side: reviewers
        # need to see overlaps before approving. Chips carry names here.
        context.update(build_calendar(
            session, year=year, month=month, viewer_id=user.id,
            base="/dashboard/leave/manage", label="name",
        ))
    return templates.TemplateResponse(request, "leave_manage.html", context)


def _review(session, request_id, user, new_status):
    leave = session.get(LeaveRequest, request_id)
    # Only a still-pending request the reviewer is allowed to act on (not their
    # own — can_review) changes; otherwise silent no-op.
    if (
        leave is not None
        and leave.status == LeaveStatus.PENDING
        and can_review(user, leave)
    ):
        leave.status = new_status
        leave.reviewed_by = user.full_name
        leave.reviewed_at = datetime.now(timezone.utc)
        session.add(leave)
        session.commit()


@router.post("/dashboard/leave/{request_id}/approve")
def approve_leave(
    request_id: int,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*LEAVE_REVIEWERS)),
):
    _review(session, request_id, user, LeaveStatus.APPROVED)
    return RedirectResponse(url="/dashboard/leave/manage", status_code=303)


@router.post("/dashboard/leave/{request_id}/reject")
def reject_leave(
    request_id: int,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*LEAVE_REVIEWERS)),
):
    _review(session, request_id, user, LeaveStatus.REJECTED)
    return RedirectResponse(url="/dashboard/leave/manage", status_code=303)
