"""Admin screens for the shared-devices module.

Kept out of routers/admin.py (already a full user-management module) and out
of routers/devices.py (a different audience: everyone reads there, only admins
write here). Same shapes as admin.py otherwise — a list page, a form page for
both new and edit, and POST handlers that re-render the form with catalog-key
errors rather than redirecting on failure.

Endpoints and consumables are edited as repeating rows in the same form and
submitted as parallel lists. On save the device's existing rows are deleted
and re-inserted from what came back. That is deliberate: it keeps the handler
short and correct without per-row identity tracking, and these are a handful
of rows describing one device, not a data set worth diffing.
"""

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from ..auth import require_role
from ..database import get_session
from ..devices import rooms_with_devices, validate_device_fields
from ..models import (
    Device,
    DeviceAccess,
    DeviceEndpoint,
    DeviceIssue,
    DeviceKind,
    DeviceSupply,
    Role,
    Room,
    User,
)
from ..templating import templates

router = APIRouter()

MOUNTS = ("floor", "wall", "ceiling")


def _to_float(value, default=0.0):
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return default


def _render_form(request, admin, session, *, mode, target=None, values=None,
                 errors=None):
    """Render the add/edit form. `values` is the raw submitted data on a failed
    save, so the admin never loses what they typed."""
    if values is None:
        if target is not None:
            values = {
                "name": target.name,
                "kind": target.kind.value,
                "model": target.model or "",
                "room_id": str(target.room_id),
                "x": f"{target.x:g}",
                "z": f"{target.z:g}",
                "mount": target.mount,
                "notes": target.notes or "",
                "endpoints": [
                    {"label": e.label, "value": e.value, "copyable": e.copyable}
                    for e in session.exec(
                        select(DeviceEndpoint)
                        .where(DeviceEndpoint.device_id == target.id)
                        .order_by(DeviceEndpoint.sort_order, DeviceEndpoint.id)
                    ).all()
                ],
                "supplies": [
                    {"label": s.label, "level": str(s.level_pct), "unit": s.unit}
                    for s in session.exec(
                        select(DeviceSupply)
                        .where(DeviceSupply.device_id == target.id)
                        .order_by(DeviceSupply.id)
                    ).all()
                ],
                "access": [
                    a.role.value for a in session.exec(
                        select(DeviceAccess).where(DeviceAccess.device_id == target.id)
                    ).all()
                ],
            }
        else:
            values = {
                "name": "", "kind": DeviceKind.PRINTER.value, "model": "",
                "room_id": "", "x": "1", "z": "1", "mount": "floor",
                "notes": "", "endpoints": [], "supplies": [], "access": [],
            }
    # Always offer a few blank rows so adding a detail needs no JavaScript.
    blank_endpoint = {"label": "", "value": "", "copyable": False}
    blank_supply = {"label": "", "level": "100", "unit": "%"}
    values = dict(values)
    values["endpoints"] = list(values["endpoints"]) + [dict(blank_endpoint) for _ in range(3)]
    values["supplies"] = list(values["supplies"]) + [dict(blank_supply) for _ in range(2)]

    return templates.TemplateResponse(
        request,
        "admin_device_form.html",
        {
            "user": admin,
            "mode": mode,
            "target": target,
            "form": values,
            "errors": errors or [],
            "rooms": session.exec(select(Room).order_by(Room.floor, Room.name)).all(),
            "kinds": [kind.value for kind in DeviceKind],
            "mounts": MOUNTS,
            "roles": [role.value for role in Role],
        },
    )


def _save_children(session, device_id, endpoint_label, endpoint_value,
                   endpoint_copyable, supply_label, supply_level, supply_unit,
                   access):
    """Replace a device's endpoints, supplies and access rows with what the
    form submitted. Blank rows are dropped, which is how you delete one."""
    for model in (DeviceEndpoint, DeviceSupply, DeviceAccess):
        for row in session.exec(select(model).where(model.device_id == device_id)).all():
            session.delete(row)

    order = 0
    for index, (label, value) in enumerate(zip(endpoint_label, endpoint_value)):
        if not label.strip() or not value.strip():
            continue
        session.add(DeviceEndpoint(
            device_id=device_id, label=label.strip(), value=value.strip(),
            # Checkbox lists only submit the CHECKED rows' indices, so the
            # value carried by each checkbox is its row index.
            copyable=str(index) in endpoint_copyable, sort_order=order,
        ))
        order += 1

    for label, level, unit in zip(supply_label, supply_level, supply_unit):
        if not label.strip():
            continue
        session.add(DeviceSupply(
            device_id=device_id, label=label.strip(),
            level_pct=max(0, min(100, int(_to_float(level, 100)))),
            unit=unit.strip() or "%",
        ))

    for role in access:
        session.add(DeviceAccess(device_id=device_id, role=Role(role)))


@router.get("/admin/devices")
def list_devices(
    request: Request,
    session: Session = Depends(get_session),
    admin: User = Depends(require_role(Role.ADMIN)),
):
    # Open faults first: this page is the admin's work queue as well as the
    # inventory, and a jammed printer matters more than the inventory does.
    open_issues = session.exec(
        select(DeviceIssue).where(DeviceIssue.resolved_at.is_(None))
        .order_by(DeviceIssue.detected_at)
    ).all()
    devices_by_id = {
        device.id: device for device in session.exec(select(Device)).all()
    }
    return templates.TemplateResponse(
        request,
        "admin_devices.html",
        {
            "user": admin,
            "rooms": rooms_with_devices(session),
            "open_issues": [
                {"issue": issue, "device": devices_by_id.get(issue.device_id)}
                for issue in open_issues
                if issue.device_id in devices_by_id
            ],
        },
    )


@router.get("/admin/devices/new")
def new_device_form(
    request: Request,
    session: Session = Depends(get_session),
    admin: User = Depends(require_role(Role.ADMIN)),
):
    return _render_form(request, admin, session, mode="new")


@router.get("/admin/devices/{device_id}/edit")
def edit_device_form(
    device_id: int,
    request: Request,
    session: Session = Depends(get_session),
    admin: User = Depends(require_role(Role.ADMIN)),
):
    device = session.get(Device, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not found.")
    return _render_form(request, admin, session, mode="edit", target=device)


def _collect(name, kind, model, room_id, x, z, mount, notes,
             endpoint_label, endpoint_value, endpoint_copyable,
             supply_label, supply_level, supply_unit, access):
    """The submitted form as the dict _render_form re-renders on failure."""
    return {
        "name": name, "kind": kind, "model": model, "room_id": room_id,
        "x": x, "z": z, "mount": mount, "notes": notes,
        "endpoints": [
            {"label": lbl, "value": val, "copyable": str(i) in endpoint_copyable}
            for i, (lbl, val) in enumerate(zip(endpoint_label, endpoint_value))
            if lbl.strip() or val.strip()
        ],
        "supplies": [
            {"label": lbl, "level": lvl, "unit": unit}
            for lbl, lvl, unit in zip(supply_label, supply_level, supply_unit)
            if lbl.strip()
        ],
        "access": list(access),
    }


@router.post("/admin/devices")
def create_device(
    request: Request,
    name: str = Form(""),
    kind: str = Form(DeviceKind.PRINTER.value),
    model: str = Form(""),
    room_id: str = Form(""),
    x: str = Form("0"),
    z: str = Form("0"),
    mount: str = Form("floor"),
    notes: str = Form(""),
    endpoint_label: list[str] = Form(default=[]),
    endpoint_value: list[str] = Form(default=[]),
    endpoint_copyable: list[str] = Form(default=[]),
    supply_label: list[str] = Form(default=[]),
    supply_level: list[str] = Form(default=[]),
    supply_unit: list[str] = Form(default=[]),
    access: list[str] = Form(default=[]),
    session: Session = Depends(get_session),
    admin: User = Depends(require_role(Role.ADMIN)),
):
    rooms = session.exec(select(Room)).all()
    room_ref = int(room_id) if room_id.isdigit() else -1
    errors = validate_device_fields(name, room_ref, _to_float(x), _to_float(z), rooms)
    if errors:
        values = _collect(name, kind, model, room_id, x, z, mount, notes,
                          endpoint_label, endpoint_value, endpoint_copyable,
                          supply_label, supply_level, supply_unit, access)
        return _render_form(request, admin, session, mode="new",
                            values=values, errors=errors)

    device = Device(
        room_id=room_ref, name=name.strip(), kind=DeviceKind(kind),
        model=model.strip() or None, x=_to_float(x), z=_to_float(z),
        mount=mount if mount in MOUNTS else "floor",
        notes=notes.strip() or None,
    )
    session.add(device)
    session.commit()
    session.refresh(device)
    _save_children(session, device.id, endpoint_label, endpoint_value,
                   endpoint_copyable, supply_label, supply_level, supply_unit,
                   access)
    session.commit()
    return RedirectResponse("/admin/devices", status_code=303)


@router.post("/admin/devices/{device_id}")
def update_device(
    device_id: int,
    request: Request,
    name: str = Form(""),
    kind: str = Form(DeviceKind.PRINTER.value),
    model: str = Form(""),
    room_id: str = Form(""),
    x: str = Form("0"),
    z: str = Form("0"),
    mount: str = Form("floor"),
    notes: str = Form(""),
    endpoint_label: list[str] = Form(default=[]),
    endpoint_value: list[str] = Form(default=[]),
    endpoint_copyable: list[str] = Form(default=[]),
    supply_label: list[str] = Form(default=[]),
    supply_level: list[str] = Form(default=[]),
    supply_unit: list[str] = Form(default=[]),
    access: list[str] = Form(default=[]),
    session: Session = Depends(get_session),
    admin: User = Depends(require_role(Role.ADMIN)),
):
    device = session.get(Device, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not found.")

    rooms = session.exec(select(Room)).all()
    room_ref = int(room_id) if room_id.isdigit() else -1
    errors = validate_device_fields(name, room_ref, _to_float(x), _to_float(z), rooms)
    if errors:
        values = _collect(name, kind, model, room_id, x, z, mount, notes,
                          endpoint_label, endpoint_value, endpoint_copyable,
                          supply_label, supply_level, supply_unit, access)
        return _render_form(request, admin, session, mode="edit", target=device,
                            values=values, errors=errors)

    device.name = name.strip()
    device.kind = DeviceKind(kind)
    device.model = model.strip() or None
    device.room_id = room_ref
    device.x = _to_float(x)
    device.z = _to_float(z)
    device.mount = mount if mount in MOUNTS else "floor"
    device.notes = notes.strip() or None
    session.add(device)
    _save_children(session, device.id, endpoint_label, endpoint_value,
                   endpoint_copyable, supply_label, supply_level, supply_unit,
                   access)
    session.commit()
    return RedirectResponse("/admin/devices", status_code=303)


@router.post("/admin/devices/{device_id}/delete")
def delete_device(
    device_id: int,
    request: Request,
    session: Session = Depends(get_session),
    admin: User = Depends(require_role(Role.ADMIN)),
):
    device = session.get(Device, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not found.")
    # Children go too. A device row left behind by its endpoints would still
    # render as a nameless box in the 3D scene, and its fault log would point
    # at nothing.
    for model in (DeviceEndpoint, DeviceSupply, DeviceAccess, DeviceIssue):
        for row in session.exec(select(model).where(model.device_id == device_id)).all():
            session.delete(row)
    session.delete(device)
    session.commit()
    return RedirectResponse("/admin/devices", status_code=303)
