"""Development-only helper: scrambles the simulated facilities into a
varied spread of statuses, so the dashboard shows every case at once
(healthy / warning / unattended alarm / alarm being handled).

Why this exists: ALARM used to be a dead-end state, and because statuses
are persisted in SQLite the demo DB could drift into "all alarms" over a
long-running simulation. The simulator itself now keeps things varied
over time (see app/simulation.py), but this script gives an instant,
*guaranteed* spread — handy right before a demo or for screenshots.

Usage (with the venv activated, from the project root):
    python scripts/reset_facilities.py
"""

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session, select

from app.database import engine, init_db
from app.models import Facility, FacilityStatus
from app.simulation import SIMULATED_RESPONDERS

# A fixed spread (a dozen entries) so every status is guaranteed to be on
# screen at once; it's shuffled across whatever facilities exist, and
# topped up with healthy ones if there happen to be more than a dozen.
SPREAD = (
    [FacilityStatus.HEALTHY] * 5
    + [FacilityStatus.WARNING] * 2
    + [FacilityStatus.ALARM] * 3
    + [FacilityStatus.ALARM_ACKNOWLEDGED] * 2
)


def main() -> None:
    init_db()

    with Session(engine) as session:
        facilities = session.exec(select(Facility)).all()
        if not facilities:
            print("No facilities found — run scripts/seed_facilities.py first.")
            return

        statuses = list(SPREAD)
        while len(statuses) < len(facilities):
            statuses.append(FacilityStatus.HEALTHY)
        random.shuffle(statuses)

        for facility, status in zip(facilities, statuses):
            facility.status = status
            # Only the "being handled" state names a responder; every
            # other state has nobody on it.
            facility.acknowledged_by = (
                random.choice(SIMULATED_RESPONDERS)
                if status == FacilityStatus.ALARM_ACKNOWLEDGED
                else None
            )
            session.add(facility)

        session.commit()

        counts = {}
        for facility in facilities:
            counts[facility.status.value] = counts.get(facility.status.value, 0) + 1
        spread = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items()))
        print(f"Reset {len(facilities)} facilities to a varied spread ({spread}).")


if __name__ == "__main__":
    main()
