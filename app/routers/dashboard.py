"""Dashboard routes.

The manager's `/dashboard` is now a landing page: a hero plus a grid of
navigation cards (one per section), rather than the facility map itself. The
sites map + list moved to its own page, `/dashboard/sites`, so the landing
page stays light (no map, no WebSocket) until you actually open Sites.

Staff and field-worker `/dashboard` views are unchanged: staff still get a
placeholder, field workers still get their alarms-only list — see
templates/dashboard.html and static/app.js.
"""

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from ..auth import require_role, require_user
from ..availability import (
    WEEKDAY_KEYS,
    compute_availability,
    now_in_company_tz,
    parse_work_days,
)
from ..database import get_session
from ..devices import has_unattended_issue
from ..leave import approved_user_ids_on
from ..leave_calendar import CALENDAR_VIEW, build_calendar, resolve_view
from ..models import Facility, FacilityStatus, LeaveRequest, LeaveStatus, Role, User
from ..problems import assign_open_problem, open_problem_for, problems_for
from ..templating import templates
from ..ws import facility_payload, manager

router = APIRouter()

# The administrative roles that share the employee-status page: managers run the
# team, HR plans leave against availability, admins administer people. Same page
# for all three (Tommaso, 2026-08-19).
EMPLOYEE_VIEW_ROLES = (Role.MANAGER, Role.HR, Role.ADMIN)

# The manager landing page's navigation cards. `available` cards link to a
# built section; the rest render as greyed-out "coming soon" placeholders
# that advertise the roadmap (see README). Titles/descriptions are looked up
# by id in the catalogs (home.card.<id>.title / .desc). Adding a module here
# is all it takes to surface it on the home page.
# "My leave" is available to EVERY role (everyone's an employee); HR and admins
# additionally get "Leave management". Defined once and reused across the
# per-role card lists below so the hrefs/ids stay in one place.
_MY_LEAVE_CARD = {"id": "leave", "href": "/dashboard/leave", "available": True}
_LEAVE_ADMIN_CARD = {"id": "leave_admin", "href": "/dashboard/leave/manage", "available": True}
# Shared office equipment — every role gets it, because the person hunting for
# the nearest printer might hold any of them. `alerts` is the string "devices"
# rather than True so _section_cards.html can tell which feed should make this
# particular card pulse (see has_device_issue below).
_DEVICES_CARD = {"id": "devices", "href": "/dashboard/devices",
                 "available": True, "alerts": "devices"}

MANAGER_SECTIONS = [
    {"id": "sites", "href": "/dashboard/sites", "available": True, "alerts": True},
    {"id": "employees", "href": "/dashboard/employees", "available": True},
    _MY_LEAVE_CARD,
    {"id": "changelog", "href": None, "available": False},
    _DEVICES_CARD,
]

# The admin landing cards. Admin is people/system administration: user
# management + leave review (admins can approve/reject like HR — see
# routers/leave.LEAVE_REVIEWERS) + employee status (the same page managers and
# HR get — it's the administrative view of people, Tommaso 2026-08-19) + their
# own leave; settings/logs placeholders.
ADMIN_SECTIONS = [
    {"id": "users", "href": "/admin/users", "available": True},
    {"id": "employees", "href": "/dashboard/employees", "available": True},
    _LEAVE_ADMIN_CARD,
    _MY_LEAVE_CARD,
    _DEVICES_CARD,
    {"id": "devices_admin", "href": "/admin/devices", "available": True},
    {"id": "settings", "href": None, "available": False},
    {"id": "logs", "href": "/admin/logs", "available": True},
]

# The field worker's landing cards — same card pattern as the manager/admin
# homes. "my_sites" (their actionable alarms + attention cases) is built and
# lives on its own page. `alerts` lets it pulse when a site is in unattended
# alarm.
FIELD_WORKER_SECTIONS = [
    {"id": "my_sites", "href": "/dashboard/my-sites", "available": True, "alerts": True},
    _DEVICES_CARD,
    _MY_LEAVE_CARD,
]

# Staff have no operational module (see README) — but they're employees, so
# they get the "My leave" card too.
STAFF_SECTIONS = [
    _DEVICES_CARD,
    _MY_LEAVE_CARD,
]

# The HR landing cards. HR is people-data administration: leave review (built),
# employee status (shared with managers — HR plans leave against availability),
# their own leave; complaints (reclami) is still a roadmap placeholder.
HR_SECTIONS = [
    _LEAVE_ADMIN_CARD,
    {"id": "employees", "href": "/dashboard/employees", "available": True},
    _MY_LEAVE_CARD,
    _DEVICES_CARD,
    {"id": "complaints", "href": None, "available": False},
]

# Which landing cards each role's /dashboard shows. Every role now gets a card
# grid (see dashboard.html).
_SECTIONS_BY_ROLE = {
    Role.MANAGER: MANAGER_SECTIONS,
    Role.ADMIN: ADMIN_SECTIONS,
    Role.FIELD_WORKER: FIELD_WORKER_SECTIONS,
    Role.STAFF: STAFF_SECTIONS,
    Role.HR: HR_SECTIONS,
}


@router.get("/dashboard")
def dashboard(
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_user),
):
    # A cheap load-time check so the "Sites"/"My sites" card can pulse when a
    # site needs attention. The home stays light otherwise — this is a single
    # query, not the live WebSocket feed (that only runs on the sites pages).
    has_alarm = False
    if user.role in (Role.MANAGER, Role.FIELD_WORKER):
        has_alarm = session.exec(
            select(Facility).where(
                Facility.status == FacilityStatus.ALARM,
                # A decommissioned site isn't on the map, so a card pulsing
                # for one would send the manager looking for something that
                # isn't there.
                Facility.decommissioned_on.is_(None),
            )
        ).first() is not None
    # Same idea for the devices card: it pulses while some device has an open
    # fault nobody has taken in charge. One cheap query, like has_alarm above.
    has_device_issue = has_unattended_issue(session)
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "user": user,
            "sections": _SECTIONS_BY_ROLE.get(user.role),
            "has_alarm": has_alarm,
            "has_device_issue": has_device_issue,
        },
    )


@router.get("/dashboard/sites")
def sites(request: Request, user: User = Depends(require_role(Role.MANAGER))):
    # The facility map + list, split out of the landing page. Manager-only
    # (field workers get their own /dashboard/my-sites view); the other roles
    # get the standard 403 from require_role.
    return templates.TemplateResponse(request, "sites.html", {"user": user})


@router.get("/dashboard/my-sites")
def my_sites(request: Request, user: User = Depends(require_role(Role.FIELD_WORKER))):
    # The field worker's actionable view — their alarms + attention cases,
    # split out of the landing page (which is now a card grid like the
    # manager's). Field-worker-only; the live lists are rendered client-side
    # from the same feed as the manager sites page (see app.js).
    return templates.TemplateResponse(request, "my_sites.html", {"user": user})


@router.get("/dashboard/employees")
def employees(
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*EMPLOYEE_VIEW_ROLES)),
):
    # Availability is COMPUTED from each user's work schedule at request time
    # (see app/availability.py) — nothing is stored. Approved leave covering
    # today overrides the schedule (shows "On leave").
    now = now_in_company_tz()
    on_leave_ids = approved_user_ids_on(now.date(), session.exec(select(LeaveRequest)).all())
    rows = [
        {
            "user": u,
            "availability": compute_availability(u, now, on_leave=u.id in on_leave_ids).value,
            "day_keys": [WEEKDAY_KEYS[d] for d in sorted(parse_work_days(u.work_days))],
            "start": u.work_start.strftime("%H:%M"),
            "end": u.work_end.strftime("%H:%M"),
        }
        for u in session.exec(select(User).order_by(User.full_name)).all()
    ]
    return templates.TemplateResponse(request, "employees.html", {"user": user, "rows": rows})


@router.get("/dashboard/employees/{employee_id}")
def employee_detail(
    employee_id: int,
    request: Request,
    view: str = "list",
    year: str = "",
    month: str = "",
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*EMPLOYEE_VIEW_ROLES)),
):
    # A single employee's profile: schedule, current availability, and a
    # read-only view of their leave (approved + pending, newest first — rejected
    # requests are left out) as either a list or a month calendar.
    # This is where a MANAGER sees leave dates: managers get no all-employees
    # calendar, only one person at a time (Tommaso, 2026-08-19).
    employee = session.get(User, employee_id)
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found.")
    now = now_in_company_tz()
    all_leave = session.exec(
        select(LeaveRequest).where(LeaveRequest.user_id == employee_id)
    ).all()
    on_leave = employee_id in approved_user_ids_on(now.date(), all_leave)
    leave = sorted(
        (r for r in all_leave if r.status != LeaveStatus.REJECTED),
        key=lambda r: (r.start_date, r.id or 0),
        reverse=True,
    )
    context = {
        "user": user,
        "employee": employee,
        "availability": compute_availability(employee, now, on_leave=on_leave).value,
        "day_keys": [WEEKDAY_KEYS[d] for d in sorted(parse_work_days(employee.work_days))],
        "start": employee.work_start.strftime("%H:%M"),
        "end": employee.work_end.strftime("%H:%M"),
        "leave": leave,
        "view": resolve_view(view),
    }
    if context["view"] == CALENDAR_VIEW:
        context.update(build_calendar(
            session, year=year, month=month, viewer_id=user.id,
            base=f"/dashboard/employees/{employee_id}", label="type",
            only_user_id=employee_id,
        ))
    return templates.TemplateResponse(request, "employee_detail.html", context)


@router.get("/dashboard/sites/{facility_id}")
def site_detail(
    facility_id: int,
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(Role.MANAGER, Role.FIELD_WORKER)),
):
    # Both managers and field workers reach this page — the template branches
    # on the role: managers assign/reassign a worker, field workers resolve an
    # alarm they hold or complete an attention case (see facility_detail.html).
    facility = session.get(Facility, facility_id)
    if facility is None:
        raise HTTPException(status_code=404, detail="Facility not found.")
    return templates.TemplateResponse(
        request,
        "facility_detail.html",
        {
            "user": user,
            "facility": facility,
            "open_problem": open_problem_for(session, facility_id),
            "problems": problems_for(session, facility_id, severity="alarm"),
            "warnings": problems_for(session, facility_id, severity="warning"),
            "workers": session.exec(
                select(User).where(User.role == Role.FIELD_WORKER).order_by(User.full_name)
            ).all(),
        },
    )


@router.post("/dashboard/sites/{facility_id}/assign")
async def assign_worker(
    facility_id: int,
    request: Request,
    worker_id: int = Form(...),
    session: Session = Depends(get_session),
    user: User = Depends(require_role(Role.MANAGER)),
):
    facility = session.get(Facility, facility_id)
    if facility is None:
        raise HTTPException(status_code=404, detail="Facility not found.")
    worker = session.get(User, worker_id)
    # Only a real field worker can be assigned, and only while the site has an
    # active problem (i.e. it's in an alarm state). Assigning takes it in
    # charge, exactly like a field worker acknowledging it themselves.
    if (
        worker is not None
        and worker.role == Role.FIELD_WORKER
        and facility.status in (FacilityStatus.ALARM, FacilityStatus.ALARM_ACKNOWLEDGED)
    ):
        facility.status = FacilityStatus.ALARM_ACKNOWLEDGED
        facility.acknowledged_by = worker.full_name
        # A real technician is now on it — freeze the site from the simulator
        # (same as a field worker acknowledging it themselves).
        facility.human_held = True
        assign_open_problem(session, facility, worker.full_name)
        session.add(facility)
        session.commit()
        session.refresh(facility)
        # Broadcast so the live map/list reflect the assignment immediately.
        await manager.broadcast(facility_payload(facility))
    return RedirectResponse(f"/dashboard/sites/{facility_id}", status_code=303)


@router.post("/dashboard/sites/{facility_id}/note")
def set_problem_note(
    facility_id: int,
    request: Request,
    note: str = Form(""),
    session: Session = Depends(get_session),
    user: User = Depends(require_role(Role.MANAGER, Role.FIELD_WORKER)),
):
    # Both managers and technicians can describe an episode (Tommaso's ask):
    # the field worker on the alarm/attention they're handling, the manager on
    # any site's active episode.
    facility = session.get(Facility, facility_id)
    if facility is None:
        raise HTTPException(status_code=404, detail="Facility not found.")
    # A description is edited on the *active* episode (warning or alarm).
    problem = open_problem_for(session, facility_id)
    if problem is not None:
        problem.note = note.strip() or None
        session.add(problem)
        session.commit()
    return RedirectResponse(f"/dashboard/sites/{facility_id}", status_code=303)
