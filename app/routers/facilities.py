"""Routes for the facility status module: the JSON feed the dashboard's
JS uses to paint the map/list on page load, the WebSocket that keeps it
updated live after that, and the field-worker "take ownership" action.

See app/models.py and the README for why facility status is always
simulated (app/simulation.py), never a real monitoring/alarm feed.
"""

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from ..auth import SESSION_USER_KEY, require_role
from ..database import get_session
from ..models import Facility, FacilityStatus, Role, User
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
    return {
        "id": facility.id,
        "name": facility.name,
        "region": facility.region,
        "status": facility.status.value,
        "acknowledged_by": facility.acknowledged_by,
    }


@router.get("/api/facilities")
def list_facilities(
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*FACILITY_VIEWERS)),
):
    facilities = session.exec(select(Facility)).all()
    return [_serialize(f) for f in facilities]


@router.post("/facilities/{facility_id}/acknowledge")
async def acknowledge_facility(
    facility_id: int,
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
        session.add(facility)
        session.commit()
        session.refresh(facility)

        await manager.broadcast(facility_payload(facility))

    return RedirectResponse(url="/dashboard", status_code=303)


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
