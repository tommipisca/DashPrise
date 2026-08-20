"""Routes for the facility status module: the JSON feed the dashboard's
JS uses to paint the map/list on page load, the WebSocket that keeps it
updated live after that, and the field-worker "take ownership" action.

See app/models.py and the README for why facility status is always
simulated (app/simulation.py), never a real monitoring/alarm feed.
"""

from fastapi import APIRouter, Depends, Form, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from ..auth import SESSION_USER_KEY, require_role
from ..database import get_session
from ..geo import project
from ..models import Facility, FacilityStatus, Role, User
from ..problems import assign_open_problem, close_open_problem, open_problem_for
from ..ws import facility_payload, manager

router = APIRouter()

# The two roles whose dashboard actually includes the facility module —
# staff's dashboard doesn't (see README: office/design work isn't tied
# to live site monitoring the way management and field work are). Staff
# accounts get the same 403 from these routes as anyone else outside
# this list would.
FACILITY_VIEWERS = (Role.MANAGER, Role.FIELD_WORKER)


def _serialize(facility: Facility) -> dict:
    """Shape used for the GET /api/facilities snapshot — keyed by "id",
    matching how the front-end indexes its local `facilities` array.
    NOT the same shape as a WebSocket broadcast (see ws.py's
    facility_payload(), keyed by "facility_id") — the two are read by
    different code on the front-end, on purpose; don't merge them."""
    # The map position is computed HERE, on the server, and shipped ready to
    # draw. app.js deliberately does not re-implement the projection: the
    # constants in geo.py were calibrated against one specific SVG, and a
    # second copy of them in another language is exactly the kind of
    # duplication that drifts silently (see ws.py's facility_payload
    # docstring for the last time that happened in this project).
    #
    # A site whose registry has no coordinates yet gets nulls rather than a
    # guess — the front end lists it and simply doesn't plot it.
    map_x = map_y = None
    if facility.latitude is not None and facility.longitude is not None:
        map_x, map_y = project(facility.latitude, facility.longitude)

    return {
        "id": facility.id,
        "name": facility.name,
        "region": facility.region,
        "status": facility.status.value,
        "acknowledged_by": facility.acknowledged_by,
        # Registry fields the map needs for a marker's accessible name. The
        # rest of the registry is only shown on the detail page, which is
        # server-rendered, so it never travels through this endpoint.
        "municipality": facility.municipality,
        "map_x": map_x,
        "map_y": map_y,
    }


@router.get("/api/facilities")
def list_facilities(
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*FACILITY_VIEWERS)),
):
    # Decommissioned sites are excluded here rather than filtered on the
    # client: this endpoint feeds the map, the manager's list and the field
    # worker's alarm list, and a retired site belongs in none of them. It is
    # still reachable at its own detail page, and in the manager's registry.
    facilities = session.exec(
        select(Facility).where(Facility.decommissioned_on.is_(None))
    ).all()
    return [_serialize(f) for f in facilities]


def _safe_next(target: str, default: str) -> str:
    """Only allow redirecting back to a local path (open-redirect guard), so a
    crafted `next` can't bounce the user off-site."""
    if target.startswith("/") and not target.startswith("//"):
        return target
    return default


@router.post("/facilities/{facility_id}/acknowledge")
async def acknowledge_facility(
    facility_id: int,
    next: str = Form("/dashboard"),
    session: Session = Depends(get_session),
    user: User = Depends(require_role(Role.FIELD_WORKER)),
):
    facility = session.get(Facility, facility_id)
    if facility is None:
        raise HTTPException(status_code=404, detail="Facility not found.")

    # Idempotent on purpose: acknowledging a facility that isn't
    # currently in ALARM (e.g. the visitor's page was stale and it
    # already resolved) is a silent no-op rather than an error.
    if facility.status == FacilityStatus.ALARM:
        facility.status = FacilityStatus.ALARM_ACKNOWLEDGED
        facility.acknowledged_by = user.full_name
        # A real technician now holds this alarm: freeze it from the simulator
        # so it isn't auto-resolved before they mark it resolved themselves.
        facility.human_held = True
        assign_open_problem(session, facility, user.full_name)
        session.add(facility)
        session.commit()
        session.refresh(facility)

        await manager.broadcast(facility_payload(facility))

    # From the dashboard's quick action `next` is /dashboard (the default); from
    # the site detail page it's that site's detail URL, so taking ownership
    # there lands back on the detail page where the resolve controls now appear
    # (rather than bouncing the technician to the dashboard).
    return RedirectResponse(url=_safe_next(next, "/dashboard"), status_code=303)


@router.post("/facilities/{facility_id}/resolve")
async def resolve_facility(
    facility_id: int,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(Role.FIELD_WORKER)),
):
    """A field worker marks an alarm they hold as resolved. Only the technician
    the alarm is assigned to (or who acknowledged it) can resolve it — any other
    case is a silent no-op, like acknowledge. The episode's description, edited
    separately via the /note form, is preserved (not touched here). On success
    the site returns to HEALTHY, the freeze is lifted, and the change is
    broadcast live."""
    facility = session.get(Facility, facility_id)
    if facility is None:
        raise HTTPException(status_code=404, detail="Facility not found.")

    problem = open_problem_for(session, facility_id)
    holder = facility.acknowledged_by
    if (
        facility.status in (FacilityStatus.ALARM, FacilityStatus.ALARM_ACKNOWLEDGED)
        and problem is not None
        and problem.severity == "alarm"
        and user.full_name in (problem.assigned_to, holder)
    ):
        close_open_problem(session, facility, resolved_by=user.full_name)
        facility.status = FacilityStatus.HEALTHY
        facility.acknowledged_by = None
        facility.human_held = False
        session.add(facility)
        session.commit()
        session.refresh(facility)
        await manager.broadcast(facility_payload(facility))

    return RedirectResponse(url=f"/dashboard/sites/{facility_id}", status_code=303)


@router.post("/facilities/{facility_id}/complete-warning")
async def complete_warning(
    facility_id: int,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(Role.FIELD_WORKER)),
):
    """A field worker marks an active attention case (warning) as completed.
    Warnings aren't assigned, so any technician can complete any active one (see
    the design decision in CLAUDE.md). The attention episode closes as *cleared*
    (attributed to the technician), keeping the description edited via the /note
    form, and the site returns to HEALTHY. Silent no-op if the site isn't in
    WARNING."""
    facility = session.get(Facility, facility_id)
    if facility is None:
        raise HTTPException(status_code=404, detail="Facility not found.")

    problem = open_problem_for(session, facility_id)
    if (
        facility.status == FacilityStatus.WARNING
        and problem is not None
        and problem.severity == "warning"
    ):
        close_open_problem(session, facility, resolved_by=user.full_name)
        facility.status = FacilityStatus.HEALTHY
        session.add(facility)
        session.commit()
        session.refresh(facility)
        await manager.broadcast(facility_payload(facility))

    return RedirectResponse(url=f"/dashboard/sites/{facility_id}", status_code=303)


@router.websocket("/ws/facilities")
async def facilities_ws(websocket: WebSocket, session: Session = Depends(get_session)):
    # WebSocket handshakes carry the same session cookie as a normal
    # request, so SessionMiddleware still populates websocket.session —
    # but there's no equivalent of an HTTP redirect for a WebSocket
    # handshake, so an unauthenticated/unauthorized visitor is refused
    # instead of being sent anywhere. Calling close() here, before
    # accept() has ever been called, makes Starlette reject the
    # handshake itself with a plain HTTP 403 rather than completing the
    # WebSocket upgrade and then closing it — confirmed by the
    # integration test, since that's not obvious from the code alone.
    user_id = websocket.session.get(SESSION_USER_KEY)
    user = session.get(User, user_id) if user_id else None
    if user is None or user.role not in FACILITY_VIEWERS:
        await websocket.close(code=1008)
        return

    await manager.connect(websocket)
    try:
        while True:
            # This endpoint only ever pushes updates — it never expects
            # a message back — but it still has to call receive() in a
            # loop, because a closed connection only surfaces as
            # WebSocketDisconnect there, not from send_text() alone.
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)
