"""Unit tests for the device module's domain logic (app/devices.py)."""

import pytest
from sqlmodel import Session, SQLModel, create_engine

from app.models import (  # noqa: F401 (importing registers the tables)
    Device,
    DeviceAccess,
    DeviceEndpoint,
    DeviceIssue,
    DeviceKind,
    DeviceStatus,
    DeviceSupply,
    Role,
    Room,
)


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _room(session, name="Uffici", floor=0, x=0.0, z=0.0, w=8.0, d=5.0):
    room = Room(name=name, floor=floor, x=x, z=z, width=w, depth=d, height=3.0)
    session.add(room)
    session.commit()
    session.refresh(room)
    return room


def _device(session, room, name="HP M404", kind=DeviceKind.PRINTER, **kw):
    device = Device(room_id=room.id, name=name, kind=kind,
                    x=kw.pop("x", 1.0), z=kw.pop("z", 1.0), **kw)
    session.add(device)
    session.commit()
    session.refresh(device)
    return device


# --- model defaults -------------------------------------------------------

def test_device_defaults_to_online_and_floor_mounted(session):
    room = _room(session)
    device = _device(session, room)
    assert device.status == DeviceStatus.ONLINE
    assert device.mount == "floor"
    assert device.model is None


def test_issue_starts_open_and_unassigned(session):
    room = _room(session)
    device = _device(session, room)
    issue = DeviceIssue(device_id=device.id, reported_by="M. Rossi",
                        note="Inceppamento carta")
    session.add(issue)
    session.commit()
    session.refresh(issue)
    assert issue.resolved_at is None
    assert issue.assigned_to is None
    assert issue.detected_at is not None


def test_endpoint_and_supply_attach_to_a_device(session):
    room = _room(session)
    device = _device(session, room)
    session.add(DeviceEndpoint(device_id=device.id, label="Percorso di rete",
                               value=r"\PRISE-SRV\HP-UFF-01", copyable=True))
    session.add(DeviceSupply(device_id=device.id, label="Toner nero",
                             level_pct=72, unit="%"))
    session.add(DeviceAccess(device_id=device.id, role=Role.STAFF))
    session.commit()
    assert session.get(DeviceEndpoint, 1).copyable is True
    assert session.get(DeviceSupply, 1).level_pct == 72
    assert session.get(DeviceAccess, 1).role == Role.STAFF


from types import SimpleNamespace  # noqa: E402

from app.devices import (  # noqa: E402
    allowed_roles,
    can_manage_issues,
    can_use,
    device_bundle,
    floors,
    has_unattended_issue,
    issues_for,
    open_issue_for,
    report_issue,
    resolve_issue,
    rooms_with_devices,
    scene_payload,
    take_issue,
)


def _user(role, name="Test User"):
    return SimpleNamespace(role=role, full_name=name)


# --- permissions ----------------------------------------------------------

def test_only_admin_manages_issues():
    assert can_manage_issues(_user(Role.ADMIN)) is True
    for role in (Role.MANAGER, Role.STAFF, Role.FIELD_WORKER, Role.HR):
        assert can_manage_issues(_user(role)) is False


def test_device_with_no_access_rows_is_open_to_everyone():
    assert can_use(1, Role.FIELD_WORKER, []) is True
    assert allowed_roles(1, []) == []


def test_device_with_access_rows_is_restricted_to_them():
    rows = [DeviceAccess(device_id=1, role=Role.STAFF),
            DeviceAccess(device_id=1, role=Role.MANAGER)]
    assert can_use(1, Role.STAFF, rows) is True
    assert can_use(1, Role.FIELD_WORKER, rows) is False
    assert allowed_roles(1, rows) == [Role.STAFF, Role.MANAGER]


def test_access_rows_for_other_devices_are_ignored():
    rows = [DeviceAccess(device_id=2, role=Role.STAFF)]
    assert can_use(1, Role.FIELD_WORKER, rows) is True


# --- issue lifecycle ------------------------------------------------------

def test_report_creates_an_open_issue_and_sets_error_status(session):
    room = _room(session)
    device = _device(session, room)
    issue = report_issue(session, device, "M. Rossi", "Inceppamento carta")
    assert issue.resolved_at is None
    assert issue.reported_by == "M. Rossi"
    assert session.get(Device, device.id).status == DeviceStatus.ERROR


def test_reporting_twice_reuses_the_open_issue(session):
    room = _room(session)
    device = _device(session, room)
    first = report_issue(session, device, "M. Rossi", "Inceppamento")
    second = report_issue(session, device, "L. Bianchi", "Ancora inceppata")
    assert second.id == first.id
    # The newer description is appended, not silently lost.
    assert "Ancora inceppata" in second.note


def test_take_then_resolve(session):
    room = _room(session)
    device = _device(session, room)
    issue = report_issue(session, device, "M. Rossi", "Inceppamento")
    take_issue(session, issue, "A. Tecnico")
    assert issue.assigned_to == "A. Tecnico"
    assert issue.assigned_at is not None
    assert open_issue_for(session, device.id) is not None

    resolve_issue(session, issue, "A. Tecnico")
    assert issue.resolved_at is not None
    assert issue.resolved_by == "A. Tecnico"
    assert open_issue_for(session, device.id) is None
    # Resolving returns the device to service.
    assert session.get(Device, device.id).status == DeviceStatus.ONLINE


def test_resolving_without_taking_still_attributes_the_resolver(session):
    room = _room(session)
    device = _device(session, room)
    issue = report_issue(session, device, "M. Rossi", None)
    resolve_issue(session, issue, "A. Tecnico")
    assert issue.resolved_by == "A. Tecnico"


def test_issues_for_lists_newest_first(session):
    room = _room(session)
    device = _device(session, room)
    old = report_issue(session, device, "M. Rossi", "Primo")
    resolve_issue(session, old, "A. Tecnico")
    new = report_issue(session, device, "M. Rossi", "Secondo")
    assert [i.id for i in issues_for(session, device.id)] == [new.id, old.id]


def test_unattended_issue_detection(session):
    room = _room(session)
    device = _device(session, room)
    assert has_unattended_issue(session) is False
    issue = report_issue(session, device, "M. Rossi", None)
    assert has_unattended_issue(session) is True
    take_issue(session, issue, "A. Tecnico")
    # Taken in charge => attended, so the landing card stops pulsing.
    assert has_unattended_issue(session) is False


# --- grouping and payloads ------------------------------------------------

def test_rooms_with_devices_groups_and_keeps_empty_rooms(session):
    offices = _room(session, name="Uffici", floor=0)
    empty = _room(session, name="Magazzino", floor=1, x=20.0)
    _device(session, offices, name="HP M404")
    _device(session, offices, name="Plotter", kind=DeviceKind.PLOTTER)

    rooms = rooms_with_devices(session)
    by_name = {r["room"].name: r for r in rooms}
    assert [d.name for d in by_name["Uffici"]["devices"]] == ["HP M404", "Plotter"]
    assert by_name["Magazzino"]["devices"] == []
    assert by_name["Magazzino"]["room"].id == empty.id


def test_rooms_with_devices_can_filter_by_floor(session):
    _room(session, name="Uffici", floor=0)
    _room(session, name="Magazzino", floor=1, x=20.0)
    assert [r["room"].name for r in rooms_with_devices(session, floor=1)] == ["Magazzino"]


def test_floors_are_sorted_and_deduplicated(session):
    _room(session, name="A", floor=1)
    _room(session, name="B", floor=0, x=20.0)
    _room(session, name="C", floor=1, x=40.0)
    assert floors(session) == [0, 1]


def test_scene_payload_is_json_safe_and_absolute(session):
    room = _room(session, name="Uffici", x=4.0, z=2.0)
    _device(session, room, name="HP M404", x=1.0, z=1.5)

    payload = scene_payload(session)
    scene_room = payload["rooms"][0]
    assert scene_room["name"] == "Uffici"
    assert scene_room["x"] == 4.0 and scene_room["width"] == 8.0

    scene_device = payload["devices"][0]
    # Device coordinates are stored relative to the room but published
    # absolute, so the renderer never has to know about the room hierarchy.
    assert scene_device["x"] == 5.0 and scene_device["z"] == 3.5
    assert scene_device["kind"] == "printer"
    assert scene_device["status"] == "online"
    assert scene_device["room_id"] == room.id


def test_device_bundle_gathers_everything_for_the_panel(session):
    room = _room(session)
    device = _device(session, room)
    session.add(DeviceEndpoint(device_id=device.id, label="IP", value="10.0.0.9",
                               copyable=True, sort_order=1))
    session.add(DeviceEndpoint(device_id=device.id, label="Percorso",
                               value=r"\SRV\P1", copyable=True, sort_order=0))
    session.add(DeviceSupply(device_id=device.id, label="Toner", level_pct=20))
    session.commit()

    bundle = device_bundle(session, device.id)
    assert bundle["device"].id == device.id
    assert bundle["room"].id == room.id
    # sort_order decides the order, not insertion order.
    assert [e.label for e in bundle["endpoints"]] == ["Percorso", "IP"]
    assert bundle["supplies"][0].level_pct == 20
    assert bundle["allowed_roles"] == []
    assert bundle["open_issue"] is None


def test_device_bundle_is_none_for_a_missing_device(session):
    assert device_bundle(session, 999) is None


# --- route guards ---------------------------------------------------------
# The repo's convention is to test the RULES rather than drive HTTP, so these
# assert the role tuples the router hands to require_role. If a router is
# refactored, these fail loudly instead of silently opening a route up.

def test_viewer_routes_are_open_to_every_role():
    from app.routers import devices as devices_router

    assert set(devices_router.VIEWER_ROLES) == {
        Role.MANAGER, Role.STAFF, Role.FIELD_WORKER, Role.HR, Role.ADMIN,
    }


def test_issue_management_is_admin_only():
    from app.routers import devices as devices_router

    assert devices_router.ISSUE_ADMIN_ROLES == (Role.ADMIN,)


# --- server-side filtering ------------------------------------------------

def _sample_rooms(session):
    offices = _room(session, name="Uffici", floor=1)
    workshop = _room(session, name="Officina", floor=0, x=20.0)
    _device(session, offices, name="Stampante uffici", model="HP M404")
    _device(session, offices, name="Plotter progetti", kind=DeviceKind.PLOTTER)
    _device(session, workshop, name="Stampante officina", model="HP M406")
    return rooms_with_devices(session)


def test_filter_by_kind(session):
    from app.devices import filter_rooms

    rooms = filter_rooms(_sample_rooms(session), kind="plotter")
    names = [d.name for r in rooms for d in r["devices"]]
    assert names == ["Plotter progetti"]


def test_filter_by_floor_keeps_empty_rooms_on_that_floor(session):
    from app.devices import filter_rooms

    rooms = filter_rooms(_sample_rooms(session), floor="0")
    assert [r["room"].name for r in rooms] == ["Officina"]


def test_search_matches_name_model_or_room(session):
    from app.devices import filter_rooms

    all_rooms = _sample_rooms(session)
    assert len([d for r in filter_rooms(all_rooms, q="M406") for d in r["devices"]]) == 1
    assert len([d for r in filter_rooms(all_rooms, q="uffici") for d in r["devices"]]) == 2
    assert filter_rooms(all_rooms, q="nonesuch") == []


def test_no_filters_keeps_every_room_including_empty_ones(session):
    from app.devices import filter_rooms

    _room(session, name="Vuota", floor=0, x=40.0)
    rooms = filter_rooms(rooms_with_devices(session))
    assert "Vuota" in [r["room"].name for r in rooms]


# --- admin form validation ------------------------------------------------

def test_validate_requires_a_name(session):
    from app.devices import validate_device_fields

    room = _room(session)
    errors = validate_device_fields("", room.id, 1.0, 1.0, [room])
    assert "admin.devices.error_name" in errors


def test_validate_requires_a_known_room(session):
    from app.devices import validate_device_fields

    room = _room(session)
    errors = validate_device_fields("Stampante", 999, 1.0, 1.0, [room])
    assert "admin.devices.error_room" in errors


def test_validate_rejects_a_position_outside_the_room(session):
    from app.devices import validate_device_fields

    # The room is 8m x 5m, so 9m along x is outside it — a device there would
    # render floating through a wall in the 3D scene.
    room = _room(session, w=8.0, d=5.0)
    errors = validate_device_fields("Stampante", room.id, 9.0, 1.0, [room])
    assert "admin.devices.error_position" in errors


def test_validate_accepts_a_position_on_the_boundary(session):
    from app.devices import validate_device_fields

    room = _room(session, w=8.0, d=5.0)
    assert validate_device_fields("Stampante", room.id, 8.0, 5.0, [room]) == []
