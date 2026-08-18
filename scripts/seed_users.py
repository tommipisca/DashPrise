"""Development-only helper: creates one test account per role.

DashPrise has no self-registration (see app/models.py) — in a real
deployment, an admin would create accounts through some future "manage
users" screen. Until that exists, this script is the stand-in, so there's
something to log in with while developing locally.

Usage (with the venv activated, from the project root):
    python scripts/seed_users.py

Safe to run more than once: existing accounts (matched by email) are
left untouched rather than duplicated or overwritten.
"""

import sys
from datetime import time
from pathlib import Path

# Allows `python scripts/seed_users.py` to import the `app` package
# without needing to install it or set PYTHONPATH manually.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session, select

from app.auth import hash_password
from app.database import engine, init_db
from app.models import Role, User

# work_days: CSV of weekday numbers (Mon=0..Sun=6). Schedules are varied so
# the manager's "employee status" view shows a mix of available/off-shift.
TEST_ACCOUNTS = [
    {
        "email": "manager@dashprise.test",
        "full_name": "Marta Manager",
        "password": "manager123",
        "role": Role.MANAGER,
        "work_days": "0,1,2,3,4",        # Mon-Fri, 09:00-17:00
        "work_start": time(9, 0),
        "work_end": time(17, 0),
    },
    {
        "email": "staff@dashprise.test",
        "full_name": "Sara Staff",
        "password": "staff123",
        "role": Role.STAFF,
        "work_days": "0,1,2,3,4,5,6",    # on call any day (effectively always available)
        "work_start": time(0, 0),
        "work_end": time(23, 59),
    },
    {
        "email": "field@dashprise.test",
        "full_name": "Franco Field",
        "password": "field123",
        "role": Role.FIELD_WORKER,
        "work_days": "5,6",              # weekend shift (off on weekdays)
        "work_start": time(9, 0),
        "work_end": time(17, 0),
    },
    {
        "email": "admin@dashprise.test",
        "full_name": "Alex Admin",
        "password": "admin123",
        "role": Role.ADMIN,
        "work_days": "0,1,2,3,4",
        "work_start": time(9, 0),
        "work_end": time(18, 0),
    },
    {
        "email": "hr@dashprise.test",
        "full_name": "Elena Rossi",
        "password": "hr123",
        "role": Role.HR,
        "work_days": "0,1,2,3,4",
        "work_start": time(9, 0),
        "work_end": time(17, 0),
    },
]


def main() -> None:
    init_db()

    with Session(engine) as session:
        for account in TEST_ACCOUNTS:
            existing = session.exec(
                select(User).where(User.email == account["email"])
            ).first()
            if existing is not None:
                print(f"Already exists, skipping: {account['email']}")
                continue

            user = User(
                email=account["email"],
                full_name=account["full_name"],
                hashed_password=hash_password(account["password"]),
                role=account["role"],
                work_days=account["work_days"],
                work_start=account["work_start"],
                work_end=account["work_end"],
            )
            session.add(user)
            print(f"Created {account['role'].value}: {account['email']} / {account['password']}")

        session.commit()


if __name__ == "__main__":
    main()
