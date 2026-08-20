"""Domain logic for the shared-devices module.

The counterpart of app/problems.py for devices: everything that isn't HTTP
lives here so the routers stay thin and the rules stay unit-testable without
a running server.

Three things are worth knowing before reading on:

  * Device.x/z are stored RELATIVE to their room, but published ABSOLUTE in
    scene_payload() — the 3D renderer should never have to know that rooms
    contain devices, it just places boxes in a world.
  * A device with NO DeviceAccess rows is open to everyone. Most office
    devices are, and demanding one row per role for the common case would
    make both the seed and the admin screen noisy.
  * Only an ADMIN takes a fault in charge or resolves it (see the DeviceIssue
    docstring in models.py for why).
"""

from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, select

from .models import (
    Device,
    DeviceAccess,
    DeviceEndpoint,
    DeviceIssue,
    DeviceStatus,
    DeviceSupply,
    Role,
    Room,
)

# Y offsets (metres) applied per mount type when placing a device in the
# scene. Kept here rather than in the renderer so the rule lives with the
# rest of the domain and can be unit-tested.
MOUNT_HEIGHTS = {"floor": 0.0, "wall": 1.6, "ceiling": 2.7}


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --- permissions ----------------------------------------------------------

def can_manage_issues(user) -> bool:
    """Who may take a device fault in charge and resolve it: admins only."""
    return user.role == Role.ADMIN


def allowed_roles(device_id: int, access_rows) -> list:
    """The roles explicitly granted this device. An EMPTY list means the
    device is unrestricted — not that nobody may use it."""
    return [row.role for row in access_rows if row.device_id == device_id]


def can_use(device_id: int, role, access_rows) -> bool:
    granted = allowed_roles(device_id, access_rows)
    return not granted or role in granted


# --- issue lifecycle ------------------------------------------------------

def open_issue_for(session: Session, device_id: int) -> Optional[DeviceIssue]:
    """The device's currently open (unresolved) fault, or None."""
    return session.exec(
        select(DeviceIssue)
        .where(DeviceIssue.device_id == device_id, DeviceIssue.resolved_at.is_(None))
        .order_by(DeviceIssue.detected_at.desc())
    ).first()


def issues_for(session: Session, device_id: int) -> list:
    """Every fault ever logged on the device, newest first."""
    return list(session.exec(
        select(DeviceIssue)
        .where(DeviceIssue.device_id == device_id)
        .order_by(DeviceIssue.detected_at.desc(), DeviceIssue.id.desc())
    ).all())


def report_issue(session: Session, device, reporter_name: str, note) -> DeviceIssue:
    """Report a fault.

    A device has at most one open issue at a time: a second report while one is
    open APPENDS its description rather than opening a duplicate, so two people
    hitting the same jammed printer produce one episode carrying both accounts
    instead of a queue of near-identical tickets.
    """
    issue = open_issue_for(session, device.id)
    text = (note or "").strip() or None
    if issue is None:
        issue = DeviceIssue(device_id=device.id, reported_by=reporter_name,
                            note=text, detected_at=_now())
    elif text:
        addition = f"{reporter_name}: {text}"
        issue.note = f"{issue.note}\n{addition}" if issue.note else addition
    device.status = DeviceStatus.ERROR
    session.add(issue)
    session.add(device)
    session.commit()
    session.refresh(issue)
    return issue


def take_issue(session: Session, issue: DeviceIssue, admin_name: str) -> DeviceIssue:
    """An admin takes the fault in charge."""
    issue.assigned_to = admin_name
    issue.assigned_at = _now()
    session.add(issue)
    session.commit()
    session.refresh(issue)
    return issue


def resolve_issue(session: Session, issue: DeviceIssue, admin_name: str) -> DeviceIssue:
    """Close the fault and put the device back in service.

    Attribution goes to whoever actually resolved it, which may differ from the
    assignee (or there may be no assignee at all — a quick fix skips the take
    step entirely).
    """
    issue.resolved_at = _now()
    issue.resolved_by = admin_name
    device = session.get(Device, issue.device_id)
    if device is not None:
        device.status = DeviceStatus.ONLINE
        session.add(device)
    session.add(issue)
    session.commit()
    session.refresh(issue)
    return issue


def has_unattended_issue(session: Session) -> bool:
    """True while some device has an open fault NOBODY has taken in charge —
    the device equivalent of an unattended alarm, used to pulse the landing
    card (see the `alerts` flag in routers/dashboard.py)."""
    return session.exec(
        select(DeviceIssue).where(
            DeviceIssue.resolved_at.is_(None),
            DeviceIssue.assigned_to.is_(None),
        )
    ).first() is not None


# --- grouping and payloads ------------------------------------------------

def floors(session: Session) -> list:
    """Every storey index that has at least one room, ascending."""
    return sorted({room.floor for room in session.exec(select(Room)).all()})


def rooms_with_devices(session: Session, floor=None) -> list:
    """Rooms (optionally one storey only), each with its devices.

    Empty rooms are KEPT: the drawer mirrors the building, and a room with no
    shared equipment is a real answer to the question people actually ask,
    which is whether there is a printer in there at all.
    """
    room_query = select(Room).order_by(Room.floor, Room.name)
    if floor is not None:
        room_query = room_query.where(Room.floor == floor)
    rooms = session.exec(room_query).all()
    devices = session.exec(select(Device).order_by(Device.id)).all()
    grouped = {}
    for device in devices:
        grouped.setdefault(device.room_id, []).append(device)
    return [{"room": room, "devices": grouped.get(room.id, [])} for room in rooms]


def filter_rooms(rooms, q="", kind="", status="", floor=""):
    """Apply the drawer's filters to the output of rooms_with_devices().

    Lives on the server rather than only in JavaScript because the drawer is
    the module's accessible interface, not a fallback: a keyboard or screen
    reader user filtering the list has to get a filtered list, JS or no JS.
    The client-side filter in office3d.js is the enhancement on top, not the
    implementation.

    Rooms whose devices are all filtered out are dropped entirely — an empty
    room is meaningful when you're browsing the building, but noise when
    you're searching for a plotter.
    """
    needle = (q or "").strip().lower()
    result = []
    for entry in rooms:
        if floor not in ("", None) and str(entry["room"].floor) != str(floor):
            continue
        devices = [
            device for device in entry["devices"]
            if (not kind or device.kind.value == kind)
            and (not status or device.status.value == status)
            and (
                not needle
                or needle in device.name.lower()
                or needle in (device.model or "").lower()
                or needle in entry["room"].name.lower()
            )
        ]
        if devices or not (needle or kind or status):
            result.append({"room": entry["room"], "devices": devices})
    return result


def scene_payload(session: Session) -> dict:
    """The JSON the 3D renderer consumes, embedded in the page server-side so
    opening the module costs no extra round trip.

    Device coordinates are converted from room-relative to absolute here — the
    single place that conversion happens. `y` comes from the mount type.
    """
    rooms = session.exec(select(Room).order_by(Room.floor, Room.id)).all()
    by_id = {room.id: room for room in rooms}
    devices = session.exec(select(Device).order_by(Device.id)).all()
    return {
        "rooms": [
            {
                "id": room.id, "name": room.name, "floor": room.floor,
                "x": room.x, "z": room.z,
                "width": room.width, "depth": room.depth, "height": room.height,
            }
            for room in rooms
        ],
        "devices": [
            {
                "id": device.id, "name": device.name,
                "kind": device.kind.value, "status": device.status.value,
                "room_id": device.room_id,
                "floor": by_id[device.room_id].floor,
                "x": by_id[device.room_id].x + device.x,
                "z": by_id[device.room_id].z + device.z,
                "y": MOUNT_HEIGHTS.get(device.mount, 0.0),
                "mount": device.mount,
            }
            for device in devices
            if device.room_id in by_id
        ],
    }


def device_bundle(session: Session, device_id: int):
    """Everything the detail panel shows for one device, or None if it's gone."""
    device = session.get(Device, device_id)
    if device is None:
        return None
    access_rows = list(session.exec(
        select(DeviceAccess).where(DeviceAccess.device_id == device_id)
    ).all())
    return {
        "device": device,
        "room": session.get(Room, device.room_id),
        "endpoints": list(session.exec(
            select(DeviceEndpoint)
            .where(DeviceEndpoint.device_id == device_id)
            .order_by(DeviceEndpoint.sort_order, DeviceEndpoint.id)
        ).all()),
        "supplies": list(session.exec(
            select(DeviceSupply)
            .where(DeviceSupply.device_id == device_id)
            .order_by(DeviceSupply.id)
        ).all()),
        "allowed_roles": allowed_roles(device_id, access_rows),
        "open_issue": open_issue_for(session, device_id),
        "issues": issues_for(session, device_id),
    }


def validate_device_fields(name, room_id, x, z, rooms) -> list:
    """Field validation for the admin device form, returning catalog KEYS
    rather than sentences — the same convention app/leave.py uses, so the
    caller renders them in the user's locale.

    The position check exists because a device outside its room's footprint
    renders floating through a wall in the 3D scene, which reads as a bug in
    the renderer rather than as bad data.
    """
    errors = []
    if not (name or "").strip():
        errors.append("admin.devices.error_name")
    room = next((r for r in rooms if r.id == room_id), None)
    if room is None:
        errors.append("admin.devices.error_room")
    elif not (0 <= x <= room.width and 0 <= z <= room.depth):
        errors.append("admin.devices.error_position")
    return errors
