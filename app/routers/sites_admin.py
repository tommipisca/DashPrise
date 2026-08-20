"""The manager's site registry: create, edit, decommission and reinstate sites.

Kept out of routers/dashboard.py (already the operational views) and out of
routers/admin.py (a different role entirely). The shape follows
routers/admin_devices.py — a list page, one form template serving both new and
edit, and POST handlers that re-render the form with catalog-key errors rather
than redirecting on failure, so nothing the manager typed is ever lost.

WHY THE MANAGER AND NOT THE ADMIN
---------------------------------
A site's *status* comes from an external authoritative system. Its *registry* —
which contract we took on, for which client, where — is a business decision no
API produces, and the manager is the operational owner of sites. The admin is
deliberately non-operational, with one documented exception for office devices;
widening that exception to sites would empty the admin/manager boundary of
meaning. Recorded in full in the increment's design doc.

ROUTE ORDER MATTERS HERE
------------------------
routers/dashboard.py owns `/dashboard/sites/{facility_id}` with an int path
parameter. FastAPI matches routes in registration order and does NOT fall
through on a type mismatch — so if that route were registered first,
`/dashboard/sites/manage` would be matched by it and rejected as a 422 instead
of reaching this module. main.py therefore includes this router BEFORE the
dashboard one, and tests/test_sites_admin.py asserts the manage page answers
200 rather than 422, so the ordering can't be quietly undone.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from ..auth import require_role
from ..database import get_session
from ..geo import PROJECTION_CONSTANTS
from ..models import Facility, PlantType, Role, User
from ..problems import open_problem_for
from ..regions import REGIONS
from ..site_registry import validate_site_fields
from ..templating import templates

router = APIRouter()

MANAGE_URL = "/dashboard/sites/manage"

# Exported so tests can assert who may reach the registry without driving HTTP,
# the same convention routers/devices.py uses for its role tuples.
MANAGE_ROLES = (Role.MANAGER,)

# The registry fields the form writes. One list, so "create" and "update" can't
# drift apart over which fields they cover.
FORM_FIELDS = (
    "name", "region", "latitude", "longitude", "plant_type", "capacity_mw",
    "commissioned_on", "address", "municipality", "province", "client",
    "contact_name", "contact_phone", "notes",
)


def _blank_values() -> dict:
    return {field: "" for field in FORM_FIELDS}


def _values_from(facility: Facility) -> dict:
    """The stored site, rendered back into form-field strings."""
    return {
        "name": facility.name or "",
        "region": facility.region or "",
        # %g so 43.5485 doesn't come back as 43.548500000000004.
        "latitude": f"{facility.latitude:g}" if facility.latitude is not None else "",
        "longitude": f"{facility.longitude:g}" if facility.longitude is not None else "",
        "plant_type": facility.plant_type.value if facility.plant_type else "",
        "capacity_mw": f"{facility.capacity_mw:g}" if facility.capacity_mw is not None else "",
        "commissioned_on": facility.commissioned_on.isoformat() if facility.commissioned_on else "",
        "address": facility.address or "",
        "municipality": facility.municipality or "",
        "province": facility.province or "",
        "client": facility.client or "",
        "contact_name": facility.contact_name or "",
        "contact_phone": facility.contact_phone or "",
        "notes": facility.notes or "",
    }


def _render_form(request, user, *, mode, target=None, values=None, errors=None):
    return templates.TemplateResponse(
        request,
        "site_form.html",
        {
            "user": user,
            "mode": mode,
            "facility": target,
            "values": values if values is not None else _blank_values(),
            "errors": errors or [],
            "regions": REGIONS,
            "plant_types": [p.value for p in PlantType],
            # Handed to the browser as data so the click-to-place map can turn
            # a click into coordinates. The constants are still declared only
            # in app/geo.py — see its docstring.
            "projection": PROJECTION_CONSTANTS,
        },
    )


def _render_list(request, user, session, *, error=None):
    facilities = session.exec(
        select(Facility).order_by(Facility.region, Facility.name)
    ).all()
    return templates.TemplateResponse(
        request,
        "sites_manage.html",
        {"user": user, "facilities": facilities, "error": error},
    )


@router.get(MANAGE_URL)
def manage_sites(
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*MANAGE_ROLES)),
):
    return _render_list(request, user, session)


@router.get(f"{MANAGE_URL}/new")
def new_site_form(
    request: Request,
    user: User = Depends(require_role(*MANAGE_ROLES)),
):
    return _render_form(request, user, mode="new")


@router.post(MANAGE_URL)
async def create_site(
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*MANAGE_ROLES)),
):
    submitted = await _submitted(request)
    errors, values = validate_site_fields(**submitted)
    if errors:
        return _render_form(request, user, mode="new", values=submitted, errors=errors)

    facility = Facility(**values)
    session.add(facility)
    session.commit()
    return RedirectResponse(MANAGE_URL, status_code=303)


@router.get(f"{MANAGE_URL}/{{facility_id}}/edit")
def edit_site_form(
    facility_id: int,
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*MANAGE_ROLES)),
):
    facility = _get(session, facility_id)
    return _render_form(request, user, mode="edit", target=facility,
                        values=_values_from(facility))


@router.post(f"{MANAGE_URL}/{{facility_id}}")
async def update_site(
    facility_id: int,
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*MANAGE_ROLES)),
):
    facility = _get(session, facility_id)
    submitted = await _submitted(request)
    errors, values = validate_site_fields(**submitted)
    if errors:
        return _render_form(request, user, mode="edit", target=facility,
                            values=submitted, errors=errors)

    for field, value in values.items():
        setattr(facility, field, value)
    session.add(facility)
    session.commit()
    return RedirectResponse(MANAGE_URL, status_code=303)


@router.post(f"{MANAGE_URL}/{{facility_id}}/decommission")
def decommission_site(
    facility_id: int,
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*MANAGE_ROLES)),
):
    facility = _get(session, facility_id)

    # Refused while an episode is open. Decommissioning would drop the site out
    # of the map and the simulator with an alarm still unresolved, and closing
    # it here would mean inventing a resolution and attributing it to nobody.
    # The manager resolves it first, then retires the site.
    if open_problem_for(session, facility.id) is not None:
        return _render_list(request, user, session, error="sites.error_open_episode")

    facility.decommissioned_on = date.today()
    # A retired site is nobody's to hold any more; leaving the flag set would
    # keep the simulator's freeze in place on a site nobody is watching.
    facility.human_held = False
    session.add(facility)
    session.commit()
    return RedirectResponse(MANAGE_URL, status_code=303)


@router.post(f"{MANAGE_URL}/{{facility_id}}/reinstate")
def reinstate_site(
    facility_id: int,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*MANAGE_ROLES)),
):
    facility = _get(session, facility_id)
    facility.decommissioned_on = None
    session.add(facility)
    session.commit()
    return RedirectResponse(MANAGE_URL, status_code=303)


def _get(session: Session, facility_id: int) -> Facility:
    facility = session.get(Facility, facility_id)
    if facility is None:
        raise HTTPException(status_code=404, detail="Site not found.")
    return facility


async def _submitted(request: Request) -> dict:
    """Every registry field, read straight off the submitted form.

    Read from the raw form rather than declared as fourteen Form(...)
    parameters: the field list already exists as FORM_FIELDS, and repeating it
    in a signature is one more place for the two to disagree. A missing field
    becomes "" rather than an error — validate_site_fields is what decides
    which fields may be empty.
    """
    form = await request.form()
    return {field: (form.get(field) or "") for field in FORM_FIELDS}
