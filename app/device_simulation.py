"""Background simulator for shared-device status and consumables.

DELIBERATELY SEPARATE from app/simulation.py. That module's _tick() is
documented as *the* swap point for the company's real site-status API; this
one's _tick() is the swap point for SNMP polling of the office devices
themselves. They are two different future replacements, and folding them into
one loop would entangle them — the day the printers start reporting for real,
the sites feed shouldn't be touched, and vice versa.

The simulator never touches a device with an OPEN ISSUE. A fault a person
reported is a fact about the physical world, and an admin may be on their way
to fix it: auto-resolving it would be exactly the bug Facility.human_held
exists to prevent on the sites side.
"""

import asyncio
import logging
import random

from sqlmodel import Session, select

from .database import engine
from .models import Device, DeviceIssue, DeviceStatus, DeviceSupply
from .ws import device_payload, manager

logger = logging.getLogger("dashprise")

# How often the simulator nudges devices. Becomes the real polling interval
# when this is swapped for live SNMP data.
TICK_SECONDS = 8

# A consumable at or below this reads as "needs attention" rather than "fine".
LOW_SUPPLY_PCT = 15

# How many devices one tick may touch. Small on purpose: a whole office
# flickering at once looks like a broken UI, not like a live feed.
DEVICES_PER_TICK = 3

# Chance a healthy device drops off the network on a given tick, and the
# chance an offline one comes back. Recovery is much likelier than failure so
# outages are brief blips rather than a slowly darkening building.
OFFLINE_CHANCE = 0.05
RECOVERY_CHANCE = 0.6


def simulatable_devices(session: Session) -> list:
    """Devices the simulator may touch: everything without an open,
    human-reported fault."""
    held = {
        issue.device_id
        for issue in session.exec(
            select(DeviceIssue).where(DeviceIssue.resolved_at.is_(None))
        ).all()
    }
    return [
        device for device in session.exec(select(Device)).all()
        if device.id not in held
    ]


def drain_supplies(supplies, amount: int = 1) -> None:
    """Consume a little of each supply, floored at zero."""
    for supply in supplies:
        supply.level_pct = max(0, supply.level_pct - amount)


def next_status(device, supplies) -> DeviceStatus:
    """The status a device's consumables imply.

    Only ONLINE and ATTENTION are derived here. ERROR belongs to a reported
    fault (a human decision) and OFFLINE to the connectivity blip in _tick(),
    so neither is inferable from supply levels.
    """
    if any(supply.level_pct <= LOW_SUPPLY_PCT for supply in supplies):
        return DeviceStatus.ATTENTION
    return DeviceStatus.ONLINE


async def _tick() -> None:
    """One simulated poll of a few devices.

    >>> REAL-API SWAP POINT <<<
    When the company's devices are polled for real (SNMP over the office
    network), THIS is the only function that changes — and where timeouts,
    retries and backoff belong. Everything downstream of it (the database
    write, device_payload(), the WebSocket push, the front end) stays exactly
    as it is.
    """
    payloads = []
    with Session(engine) as session:
        devices = simulatable_devices(session)
        if not devices:
            return

        changed = []
        for device in random.sample(devices, k=min(DEVICES_PER_TICK, len(devices))):
            supplies = list(session.exec(
                select(DeviceSupply).where(DeviceSupply.device_id == device.id)
            ).all())
            drain_supplies(supplies, amount=random.randint(0, 2))
            status = next_status(device, supplies)

            if device.status == DeviceStatus.OFFLINE:
                if random.random() >= RECOVERY_CHANCE:
                    status = DeviceStatus.OFFLINE
            elif random.random() < OFFLINE_CHANCE:
                status = DeviceStatus.OFFLINE

            for supply in supplies:
                session.add(supply)
            if device.status != status:
                device.status = status
                session.add(device)
                changed.append(device)

        session.commit()
        for device in changed:
            session.refresh(device)
        payloads = [device_payload(device) for device in changed]

    for payload in payloads:
        await manager.broadcast(payload)


async def run_device_simulation_loop() -> None:
    while True:
        try:
            await _tick()
        except Exception:
            # One bad tick must not kill the loop for the rest of the process's
            # life — log it and try again next interval.
            logger.exception("Device simulation tick failed")
        await asyncio.sleep(TICK_SECONDS)
