"""Unit tests for the device simulator's decisions (app/device_simulation.py).

The async loop itself isn't tested — the same choice tests/test_problems.py
makes for the facility simulator. What's tested is what it DECIDES: which
devices it may touch, how supplies drain, and what status a supply level
implies.
"""

import pytest
from sqlmodel import Session, SQLModel, create_engine

from app.device_simulation import drain_supplies, next_status, simulatable_devices
from app.models import (  # noqa: F401 (importing registers the tables)
    Device,
    DeviceIssue,
    DeviceKind,
    DeviceStatus,
    DeviceSupply,
    Room,
)


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _device(session, status=DeviceStatus.ONLINE):
    room = Room(name="Uffici", floor=0, x=0, z=0, width=8, depth=5, height=3)
    session.add(room)
    session.commit()
    session.refresh(room)
    device = Device(room_id=room.id, name="HP", kind=DeviceKind.PRINTER,
                    x=1, z=1, status=status)
    session.add(device)
    session.commit()
    session.refresh(device)
    return device


def test_devices_with_a_human_reported_fault_are_left_alone(session):
    """The simulator must never resolve a fault a real person reported and an
    admin may already be working on — the same rule Facility.human_held
    enforces for sites, expressed here as "has an open issue"."""
    device = _device(session, DeviceStatus.ERROR)
    session.add(DeviceIssue(device_id=device.id, reported_by="M. Rossi"))
    session.commit()
    assert simulatable_devices(session) == []


def test_a_resolved_fault_releases_the_device_again(session):
    from datetime import datetime, timezone

    device = _device(session)
    session.add(DeviceIssue(device_id=device.id, reported_by="M. Rossi",
                            resolved_at=datetime.now(timezone.utc)))
    session.commit()
    assert [d.id for d in simulatable_devices(session)] == [device.id]


def test_devices_without_an_open_issue_are_simulatable(session):
    device = _device(session)
    assert [d.id for d in simulatable_devices(session)] == [device.id]


def test_a_device_with_a_low_supply_reads_as_attention(session):
    device = _device(session)
    supplies = [DeviceSupply(device_id=device.id, label="Toner", level_pct=8)]
    assert next_status(device, supplies) == DeviceStatus.ATTENTION


def test_a_device_with_healthy_supplies_reads_as_online(session):
    device = _device(session)
    supplies = [DeviceSupply(device_id=device.id, label="Toner", level_pct=60)]
    assert next_status(device, supplies) == DeviceStatus.ONLINE


def test_a_device_with_no_supplies_reads_as_online(session):
    # A switch or an access point has nothing to run out of.
    device = _device(session)
    assert next_status(device, []) == DeviceStatus.ONLINE


def test_draining_never_goes_below_zero(session):
    device = _device(session)
    supply = DeviceSupply(device_id=device.id, label="Toner", level_pct=1)
    drain_supplies([supply], amount=5)
    assert supply.level_pct == 0
