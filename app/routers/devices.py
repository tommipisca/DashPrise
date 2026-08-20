"""Shared-devices module routes.

Two pages and three actions:

  * /dashboard/devices        — the module: the 3D office plus the drawer
                                list. The drawer is server-rendered and IS the
                                accessible interface; the scene is a
                                progressive enhancement layered on top by
                                static/office3d.js. With JavaScript off the
                                page is a plain, complete device list.
  * /dashboard/devices/{id}   — one device, server-rendered. Every device is
                                reachable here, so nothing in this module
                                exists only behind a click in a 3D canvas.

Reporting a fault is open to every role. Taking one in charge and resolving it
is ADMIN only — see the DeviceIssue docstring in models.py for why an admin,
and not a field worker, is the right person for office equipment.
"""

from fastapi import (
    APIRouter,
    Depends,
    Form,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from ..auth import SESSION_USER_KEY, require_role
from ..database import get_session
from ..devices import (
    can_manage_issues,
    can_use,
    device_bundle,
    filter_rooms,
    floors,
    report_issue,
    resolve_issue,
    rooms_with_devices,
    scene_payload,
    take_issue,
)
from ..i18n import resolve_locale, translate
from ..models import (
    Device,
    DeviceAccess,
    DeviceIssue,
    DeviceKind,
    DeviceStatus,
    Role,
    User,
)
from ..templating import templates
from ..ws import manager

router = APIRouter()

# Everyone sees the devices module: it's shared office equipment, and the
# person who needs to find the nearest printer might hold any role. Kept as a
# named constant because the tests assert on it — a route quietly opening up
# during a refactor should break something.
VIEWER_ROLES = (Role.MANAGER, Role.STAFF, Role.FIELD_WORKER, Role.HR, Role.ADMIN)

# Taking a fault in charge / resolving it. "Admin" here means the network
# administrator and IT technician, who in a company this size is one person.
ISSUE_ADMIN_ROLES = (Role.ADMIN,)


def _catalog_context(session: Session, user: User, filters=None) -> dict:
    """The context both the module page and a single device page need.

    `filters` is applied SERVER-SIDE: the drawer is the module's accessible
    interface rather than a fallback, so its filters have to work without
    JavaScript. office3d.js re-filters the same rows instantly on top.
    """
    filters = filters or {"q": "", "kind": "", "status": "", "floor": ""}
    return {
        "user": user,
        "filters": filters,
        "rooms": filter_rooms(rooms_with_devices(session), **filters),
        "floors": floors(session),
        "kinds": [kind.value for kind in DeviceKind],
        "statuses": [status.value for status in DeviceStatus],
        "access_rows": list(session.exec(select(DeviceAccess)).all()),
        "can_manage": can_manage_issues(user),
        # Default so the shared panel template never hits an undefined name
        # when it's included from a page with no single device in context.
        "allowed_role_names": "",
    }


def _require_device(session: Session, device_id: int) -> Device:
    device = session.get(Device, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not found.")
    return device


def _require_open_issue(session: Session, device_id: int, issue_id: int) -> DeviceIssue:
    issue = session.get(DeviceIssue, issue_id)
    # Checking the device matches too: an issue id from another device would
    # otherwise be actionable through the wrong device's URL.
    if issue is None or issue.device_id != device_id:
        raise HTTPException(status_code=404, detail="Issue not found.")
    return issue


@router.get("/dashboard/devices")
def devices_page(
    request: Request,
    q: str = "",
    kind: str = "",
    status: str = "",
    floor: str = "",
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*VIEWER_ROLES)),
):
    context = _catalog_context(
        session, user, {"q": q, "kind": kind, "status": status, "floor": floor}
    )
    # Always the WHOLE building, unfiltered: filtering the list shouldn't
    # make rooms disappear from the model. Embedded server-side so opening
    # the module costs no extra round trip; office3d.js reads it back out
    # of #office-scene-data.
    context["scene"] = scene_payload(session)
    return templates.TemplateResponse(request, "devices.html", context)


@router.get("/dashboard/devices/{device_id}")
def device_detail(
    device_id: int,
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*VIEWER_ROLES)),
):
    bundle = device_bundle(session, device_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail="Device not found.")
    context = _catalog_context(session, user)
    context.update(bundle)
    # Not being allowed to USE a device doesn't hide it: you can still see
    # where it is and that it exists, you're just told it isn't for you.
    context["may_use"] = can_use(device_id, user.role, context["access_rows"])
    # Role names are translated here rather than in the template: Jinja has no
    # filter that can call t() per item, and the role.<value> keys already
    # exist (base.html uses them for the header chip).
    locale = resolve_locale(request)
    context["allowed_role_names"] = ", ".join(
        translate(locale, f"role.{role.value}") for role in bundle["allowed_roles"]
    )
    return templates.TemplateResponse(request, "device_detail.html", context)


@router.post("/dashboard/devices/{device_id}/issues")
def report_device_issue(
    device_id: int,
    request: Request,
    note: str = Form(""),
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*VIEWER_ROLES)),
):
    device = _require_device(session, device_id)
    report_issue(session, device, user.full_name, note)
    return RedirectResponse(f"/dashboard/devices/{device_id}", status_code=303)


@router.post("/dashboard/devices/{device_id}/issues/{issue_id}/take")
def take_device_issue(
    device_id: int,
    issue_id: int,
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*ISSUE_ADMIN_ROLES)),
):
    issue = _require_open_issue(session, device_id, issue_id)
    # Silently ignoring an already-resolved issue rather than erroring: the
    # usual cause is a double-submit or a stale tab, not a real problem.
    if issue.resolved_at is None:
        take_issue(session, issue, user.full_name)
    return RedirectResponse(f"/dashboard/devices/{device_id}", status_code=303)


@router.post("/dashboard/devices/{device_id}/issues/{issue_id}/resolve")
def resolve_device_issue(
    device_id: int,
    issue_id: int,
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_role(*ISSUE_ADMIN_ROLES)),
):
    issue = _require_open_issue(session, device_id, issue_id)
    if issue.resolved_at is None:
        resolve_issue(session, issue, user.full_name)
    return RedirectResponse(f"/dashboard/devices/{device_id}", status_code=303)


@router.websocket("/ws/devices")
async def devices_ws(websocket: WebSocket, session: Session = Depends(get_session)):
    """Live device-status feed.

    Its own endpoint rather than reusing /ws/facilities, even though both feed
    the SAME ConnectionManager and every client filters on the message "type":
    the facility socket is restricted to the operational roles, while the
    devices module is open to everyone. Sharing the endpoint would mean either
    widening that gate or locking staff and HR out of live device status.

    A WebSocket handshake carries the session cookie like any other request,
    so websocket.session works — but there's no redirect for a handshake, so
    an unauthenticated visitor is refused. close() before accept() makes
    Starlette reject the handshake with a plain 403 rather than upgrading and
    then hanging up.
    """
    user_id = websocket.session.get(SESSION_USER_KEY)
    user = session.get(User, user_id) if user_id else None
    if user is None or user.role not in VIEWER_ROLES:
        await websocket.close(code=1008)
        return

    await manager.connect(websocket)
    try:
        while True:
            # This endpoint only ever pushes. It still has to receive in a
            # loop, because a dropped connection surfaces as
            # WebSocketDisconnect here and not from send_text().
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)
