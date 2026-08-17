"""Development-only helper: creates a moderate, fixed set of simulated
facilities to monitor.

Deliberately a small-ish, fixed set (12 facilities across 6 regions)
rather than something huge or randomly generated — enough to make the
region map and live updates feel real without turning manual testing
into a chore. See app/models.py and the README for why these are, and
must remain, simulated rather than tied to any real monitoring system.

Usage (with the venv activated, from the project root):
    python scripts/seed_facilities.py

Safe to run more than once: existing facilities (matched by name) are
left untouched rather than duplicated.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session, select

from app.database import engine, init_db
from app.models import Facility, FacilityStatus
from app.regions import REGIONS

# Two facilities per region keeps the total at a dozen: enough variety
# to make the map/list interesting, not so many that manual testing (or
# a live demo) gets hard to follow.
FACILITIES_PER_REGION = 2


def main() -> None:
    init_db()

    with Session(engine) as session:
        created = 0
        for region in REGIONS:
            for n in range(1, FACILITIES_PER_REGION + 1):
                name = f"{region} — Site {n}"
                existing = session.exec(
                    select(Facility).where(Facility.name == name)
                ).first()
                if existing is not None:
                    continue

                session.add(
                    Facility(name=name, region=region, status=FacilityStatus.HEALTHY)
                )
                created += 1

        session.commit()
        print(f"Created {created} facilit{'y' if created == 1 else 'ies'}.")
        if created == 0:
            print("(All facilities already existed — nothing to do.)")


if __name__ == "__main__":
    main()
