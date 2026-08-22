"""Admin area — user management (list / create / edit / delete).

Every route requires the ADMIN role (a non-admin gets the usual 403). The
security invariants live in app/user_admin.py and are enforced here as
defense in depth; the templates also hide the actions that would violate
them, so the normal UI never even offers them:

  * an admin can't delete their own account, and
  * the last remaining admin can't be deleted or demoted.

Forms are plain server-rendered POSTs (progressive enhancement, same as the
rest of the app); validation errors re-render the form with the submitted
values and translated messages.
"""

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from .. import rate_limit
from ..access_log import DEFAULT_LIMIT, recent_events
from ..auth import hash_password, require_role
from ..availability import parse_time, parse_work_days
from ..database import get_session
from ..models import Role, User
from ..templating import templates
from ..user_admin import count_admins, is_last_admin, validate_user_fields

router = APIRouter()

_ROLE_VALUES = {role.value for role in Role}
_VALID_WEEKDAYS = {"0", "1", "2", "3", "4", "5", "6"}


def _parse_schedule(work_days, work_start, work_end, errors):
    """Validate/normalise the work-schedule form fields, appending error keys
    to `errors`. Returns (days_csv, start_time_or_None, end_time_or_None)."""
    start = parse_time(work_start)
    end = parse_time(work_end)
    if start is None or end is None:
        errors.append("admin.error_time_invalid")
    elif start >= end:
        errors.append("admin.error_time_order")
    days_csv = ",".join(d for d in work_days if d in _VALID_WEEKDAYS)
    return days_csv, start, end


def _render_form(request, admin, *, mode, target=None, values=None,
                 errors=None, role_locked=False):
    if values is None:
        if target is not None:
            values = {
                "email": target.email,
                "full_name": target.full_name,
                "role": target.role.value,
                "work_days": [str(d) for d in sorted(parse_work_days(target.work_days))],
                "work_start": target.work_start.strftime("%H:%M"),
                "work_end": target.work_end.strftime("%H:%M"),
            }
        else:
            values = {
                "email": "",
                "full_name": "",
                "role": Role.MANAGER.value,
                "work_days": ["0", "1", "2", "3", "4"],
                "work_start": "09:00",
                "work_end": "17:00",
            }
    return templates.TemplateResponse(
        request,
        "admin_user_form.html",
        {
            "user": admin,
            "mode": mode,
            "target": target,
            "form": values,
            "errors": errors or [],
            "roles": [role.value for role in Role],
            "role_locked": role_locked,
        },
    )


@router.get("/admin/users")
def list_users(
    request: Request,
    error: str | None = None,
    session: Session = Depends(get_session),
    admin: User = Depends(require_role(Role.ADMIN)),
):
    users = session.exec(select(User).order_by(User.full_name)).all()
    return templates.TemplateResponse(
        request,
        "admin_users.html",
        {
            "user": admin,
            "users": users,
            "current_id": admin.id,
            "admin_count": count_admins(session),
            "error": error,
        },
    )


@router.get("/admin/users/new")
def new_user_form(request: Request, admin: User = Depends(require_role(Role.ADMIN))):
    return _render_form(request, admin, mode="new")


@router.post("/admin/users")
def create_user(
    request: Request,
    email: str = Form(...),
    full_name: str = Form(...),
    role: str = Form(...),
    password: str = Form(...),
    work_days: list[str] = Form(default=[]),
    work_start: str = Form(...),
    work_end: str = Form(...),
    session: Session = Depends(get_session),
    admin: User = Depends(require_role(Role.ADMIN)),
):
    errors = validate_user_fields(email, full_name, password, password_required=True)
    if role not in _ROLE_VALUES:
        errors.append("admin.error_role_invalid")
    days_csv, start_t, end_t = _parse_schedule(work_days, work_start, work_end, errors)
    clean_email = email.strip()
    if clean_email and session.exec(select(User).where(User.email == clean_email)).first():
        errors.append("admin.error_email_taken")

    if errors:
        return _render_form(
            request, admin, mode="new", errors=errors,
            values={
                "email": email, "full_name": full_name, "role": role,
                "work_days": work_days, "work_start": work_start, "work_end": work_end,
            },
        )

    session.add(User(
        email=clean_email,
        full_name=full_name.strip(),
        hashed_password=hash_password(password),
        role=Role(role),
        work_days=days_csv,
        work_start=start_t,
        work_end=end_t,
    ))
    session.commit()
    return RedirectResponse("/admin/users", status_code=303)


@router.get("/admin/users/{user_id}/edit")
def edit_user_form(
    user_id: int,
    request: Request,
    session: Session = Depends(get_session),
    admin: User = Depends(require_role(Role.ADMIN)),
):
    target = session.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    return _render_form(
        request, admin, mode="edit", target=target,
        role_locked=is_last_admin(session, target),
    )


@router.post("/admin/users/{user_id}")
def update_user(
    user_id: int,
    request: Request,
    email: str = Form(...),
    full_name: str = Form(...),
    role: str = Form(...),
    password: str = Form(""),
    work_days: list[str] = Form(default=[]),
    work_start: str = Form(...),
    work_end: str = Form(...),
    session: Session = Depends(get_session),
    admin: User = Depends(require_role(Role.ADMIN)),
):
    target = session.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")

    errors = validate_user_fields(email, full_name, password, password_required=False)
    if role not in _ROLE_VALUES:
        errors.append("admin.error_role_invalid")
    days_csv, start_t, end_t = _parse_schedule(work_days, work_start, work_end, errors)
    clean_email = email.strip()
    duplicate = session.exec(select(User).where(User.email == clean_email)).first()
    if duplicate is not None and duplicate.id != target.id:
        errors.append("admin.error_email_taken")
    # Never let the only admin be demoted out of the admin role.
    role_locked = is_last_admin(session, target)
    if role_locked and role != Role.ADMIN.value:
        errors.append("admin.error_last_admin_role")

    if errors:
        return _render_form(
            request, admin, mode="edit", target=target, errors=errors, role_locked=role_locked,
            values={
                "email": email, "full_name": full_name, "role": role,
                "work_days": work_days, "work_start": work_start, "work_end": work_end,
            },
        )

    target.email = clean_email
    target.full_name = full_name.strip()
    target.role = Role(role)
    target.work_days = days_csv
    target.work_start = start_t
    target.work_end = end_t
    if password:  # blank => keep the current password
        target.hashed_password = hash_password(password)
    session.add(target)
    session.commit()
    return RedirectResponse("/admin/users", status_code=303)


@router.post("/admin/users/{user_id}/delete")
def delete_user(
    user_id: int,
    request: Request,
    session: Session = Depends(get_session),
    admin: User = Depends(require_role(Role.ADMIN)),
):
    target = session.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    # Defense in depth — the UI already hides these actions.
    if target.id == admin.id:
        return RedirectResponse(
            "/admin/users?error=admin.error_cannot_delete_self", status_code=303
        )
    if is_last_admin(session, target):
        return RedirectResponse(
            "/admin/users?error=admin.error_cannot_delete_last_admin", status_code=303
        )
    session.delete(target)
    session.commit()
    return RedirectResponse("/admin/users", status_code=303)


@router.post("/admin/users/{user_id}/unlock")
def unlock_user(
    user_id: int,
    request: Request,
    session: Session = Depends(get_session),
    admin: User = Depends(require_role(Role.ADMIN)),
):
    """Lift the permanent lock the brute-force protection applied.

    This is the ONLY way back in for a locked account from inside the app,
    which is the trade Tommaso chose over an auto-expiring lock: recovery is
    bounded by how fast an admin answers rather than by a fixed timer. The
    one case it cannot cover — the last admin locking themselves out, with
    nobody left to click this — is what scripts/unlock_user.py is for.
    """
    target = session.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    # No-op rather than an error if they aren't locked: two admins clearing
    # the same account shouldn't produce a confusing failure for the second.
    if target.locked_at is not None:
        rate_limit.unlock(session, target, unlocked_by=admin.email)
    return RedirectResponse("/admin/users", status_code=303)


@router.get("/admin/logs")
def access_logs(
    request: Request,
    session: Session = Depends(get_session),
    admin: User = Depends(require_role(Role.ADMIN)),
):
    return templates.TemplateResponse(
        request,
        "admin_logs.html",
        {"user": admin, "events": recent_events(session), "limit": DEFAULT_LIMIT},
    )
