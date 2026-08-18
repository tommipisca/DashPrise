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
from ..models import Facility, FacilityStatus, Role, User
from ..problems import assign_open_problem, open_problem_for, problems_for
from ..templating import templates
from ..ws import facility_payload, manager

router = APIRouter()

# The manager landing page's navigation cards. `available` cards link to a
# built section; the rest render as greyed-out "coming soon" placeholders
# that advertise the roadmap (see README). Titles/descriptions are looked up
# by id in the catalogs (home.card.<id>.title / .desc). Adding a module here
# is all it takes to surface it on the home page.
MANAGER_SECTIONS = [
    {"id": "sites", "href": "/dashboard/sites", "available": True, "alerts": True},
    {"id": "employees", "href": "/dashboard/employees", "available": True},
    {"id": "changelog", "href": None, "available": False},
    {"id": "devices", "href": None, "available": False},
]

# The admin landing cards. Admin is administration-only (see models.Role):
# only "users" is built; settings/logs are roadmap placeholders.
ADMIN_SECTIONS = [
    {"id": "users", "href": "/admin/users", "available": True},
    {"id": "settings", "href": None, "available": False},
    {"id": "logs", "href": "/admin/logs", "available": True},
]

# The field worker's landing cards — same card pattern as the manager/admin
# homes. "my_sites" (their actionable alarms + attention cases) is built and
# lives on its own page; "leave" (ferie) is a roadmap placeholder. `alerts`
# lets the "my_sites" card pulse when a site is in unattended alarm.
FIELD_WORKER_SECTIONS = [
    {"id": "my_sites", "href": "/dashboard/my-sites", "available": True, "alerts": True},
    {"id": "leave", "href": None, "available": False},
]

# The HR landing cards. HR is people-data administration only (see models.Role):
# both sections are roadmap placeholders for now — leave (ferie) is the next
# module to build, complaints (reclami) is further out.
HR_SECTIONS = [
    {"id": "leave_admin", "href": None, "available": False},
    {"id": "complaints", "href": None, "available": False},
]

# Which landing cards each role's /dashboard shows. Roles not listed here get
# a non-card view instead (staff a placeholder) — see dashboard.html.
_SECTIONS_BY_ROLE = {
    Role.MANAGER: MANAGER_SECTIONS,
    Role.ADMIN: ADMIN_SECTIONS,
    Role.FIELD_WORKER: FIELD_WORKER_SECTIONS,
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
            select(Facility).where(Facility.status == FacilityStatus.ALARM)
        ).first() is not None
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "user": user,
            "sections": _SECTIONS_BY_ROLE.get(user.role),
            "has_alarm": has_alarm,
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
    user: User = Depends(require_role(Role.MANAGER)),
):
    # Availability is COMPUTED from each user's work schedule at request time
    # (see app/availability.py) — nothing is stored. Manager-only.
    now = now_in_company_tz()
    rows = [
        {
            "user": u,
            "availability": compute_availability(u, now).value,
            "day_keys": [WEEKDAY_KEYS[d] for d in sorted(parse_work_days(u.work_days))],
            "start": u.work_start.strftime("%H:%M"),
            "end": u.work_end.strftime("%H:%M"),
        }
        for u in session.exec(select(User).order_by(User.full_name)).all()
    ]
    return templates.TemplateResponse(request, "employees.html", {"user": user, "rows": rows})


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
