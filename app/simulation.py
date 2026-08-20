"""Background task that randomly mutates facility statuses over time,
standing in for a real live monitoring feed while DashPrise runs on
simulated data.

This is the stand-in for a real data source, not a permanent fixture:
in production, `_tick()` is the single place that would instead poll the
company's status API and update facilities from the real payload — the
loop, the DB write and the WebSocket broadcast around it stay identical
(TICK_SECONDS just becomes the polling interval). See models.py and the
README's "A note on scope" for the one thing that must NOT change when
that happens: DashPrise mirrors authoritative monitoring/alarm systems,
it never becomes the certified safety system itself.

The random-walk logic below is intentionally simple (weighted coin
flips, not a "real" simulation of turbine physics or anything like
that) — the point is to exercise the live-update UI and WebSocket
plumbing, not to model actual industrial equipment behaviour.
"""

import asyncio
import random

from sqlmodel import Session, select

from .database import engine
from .models import Facility, FacilityStatus
from .problems import record_transition
from .ws import facility_payload, manager

TICK_SECONDS = 5

# Chance, each tick, that the randomly-picked facility's status changes
# at all (rather than the tick being a no-op) — keeps the map from
# flickering constantly while still feeling "alive" over a short demo.
CHANGE_PROBABILITY = 0.35

# Weighted "what does this status become next" table. Key invariant kept
# from the original design: an ALARM never resolves DIRECTLY back to
# healthy — it must first be taken in charge (ALARM_ACKNOWLEDGED), exactly
# like a real alarm someone has to attend to. What changed: ALARM is no
# longer a dead-end. It used to transition only to itself, so with the
# statuses persisted in SQLite and nobody acknowledging, every facility
# eventually drifted into ALARM and stayed there ("all red"). Now each
# tick gives a small chance that a *simulated* field worker takes an
# unattended alarm (ALARM -> ALARM_ACKNOWLEDGED), which can then resolve —
# keeping a lively spread of all four statuses over time. A real field
# worker acknowledging via the UI still works the same way and can always
# beat the simulator to an alarm.
TRANSITIONS = {
    FacilityStatus.HEALTHY: [
        (FacilityStatus.HEALTHY, 0.8),
        (FacilityStatus.WARNING, 0.2),
    ],
    FacilityStatus.WARNING: [
        (FacilityStatus.WARNING, 0.4),
        (FacilityStatus.HEALTHY, 0.35),
        (FacilityStatus.ALARM, 0.25),
    ],
    FacilityStatus.ALARM: [
        (FacilityStatus.ALARM, 0.85),
        (FacilityStatus.ALARM_ACKNOWLEDGED, 0.15),
    ],
    FacilityStatus.ALARM_ACKNOWLEDGED: [
        (FacilityStatus.ALARM_ACKNOWLEDGED, 0.6),
        (FacilityStatus.HEALTHY, 0.4),
    ],
}

# Fictional handler names the simulator attributes an alarm to when it
# stands in for a field worker taking ownership, so the "being handled"
# state shows a name just like a real acknowledgement does.
SIMULATED_RESPONDERS = ["Franco Field", "Giulia Rossi", "Marco Bianchi"]


def _pick_next_status(current: FacilityStatus) -> FacilityStatus:
    options = TRANSITIONS[current]
    statuses, weights = zip(*options)
    return random.choices(statuses, weights=weights, k=1)[0]


def selectable_facilities(facilities):
    """The facilities the simulator is allowed to mutate.

    Two exclusions:

      * sites a real human is currently handling (`human_held`) — freezing
        those means an alarm a technician took in charge isn't auto-resolved
        out from under them; it waits for the human to mark it resolved.
      * decommissioned sites, which the company no longer operates. Leaving
        them in would have the feed inventing alarms for a site that isn't
        drawn anywhere, and that nobody could act on.

    See models.py for both flags.
    """
    return [f for f in facilities if not f.human_held and f.decommissioned_on is None]


async def _tick() -> None:
    with Session(engine) as session:
        facilities = selectable_facilities(session.exec(select(Facility)).all())
        if not facilities:
            return

        facility = random.choice(facilities)
        if random.random() > CHANGE_PROBABILITY:
            return

        old_status = facility.status
        new_status = _pick_next_status(old_status)
        if new_status == old_status:
            return

        facility.status = new_status
        if new_status == FacilityStatus.ALARM_ACKNOWLEDGED:
            # The simulator just stood in for a field worker taking the
            # alarm. Only attribute a simulated responder if nobody's
            # already on it — a real field worker who acknowledged via the
            # UI (or a prior simulated one) keeps their name.
            if facility.acknowledged_by is None:
                facility.acknowledged_by = random.choice(SIMULATED_RESPONDERS)
        else:
            # Any other status (escalating, or resolved back to healthy)
            # means nobody's "on" this site, so clear who was handling it.
            facility.acknowledged_by = None

        # Keep the problem log in sync with this transition: open a problem on
        # alarm, assign it on acknowledge, resolve it on return to healthy.
        record_transition(session, facility, old_status, new_status)

        session.add(facility)
        session.commit()
        session.refresh(facility)

        await manager.broadcast(facility_payload(facility))


async def run_simulation_loop() -> None:
    """Runs forever (until cancelled) — started as a background task from
    main.py's lifespan, cancelled on shutdown."""
    while True:
        await asyncio.sleep(TICK_SECONDS)
        try:
            await _tick()
        except Exception as exc:
            # A single bad tick (e.g. a transient DB hiccup) shouldn't
            # kill the whole background loop for the rest of the
            # process's lifetime — but it's still worth knowing about
            # during development, hence the print rather than a silent
            # pass.
            print(f"[simulation] tick failed: {exc!r}")
