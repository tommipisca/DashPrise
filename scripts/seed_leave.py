"""Development-only helper: seeds a few leave requests so the "My leave" and
"Leave management" views have something to show.

Usage (venv active, from the project root):
    python scripts/seed_leave.py

Safe to run more than once: it does nothing if any leave request already exists.
"""

import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session, select

from app.database import engine, init_db
from app.models import LeaveRequest, LeaveStatus, LeaveType, User


def main() -> None:
    init_db()
    today = date.today()

    with Session(engine) as session:
        if session.exec(select(LeaveRequest)).first() is not None:
            print("Leave requests already exist, skipping.")
            return

        def user(email):
            return session.exec(select(User).where(User.email == email)).first()

        staff = user("staff@dashprise.test")
        field = user("field@dashprise.test")
        hr = user("hr@dashprise.test")

        seeds = []
        if staff:
            # Approved and covering today -> staff shows "On leave" in the
            # employee-status view.
            seeds.append(LeaveRequest(
                user_id=staff.id, user_name=staff.full_name,
                leave_type=LeaveType.VACATION,
                start_date=today - timedelta(days=1), end_date=today + timedelta(days=3),
                reason="Vacanza in famiglia", status=LeaveStatus.APPROVED,
                reviewed_by="Elena Rossi",
                reviewed_at=datetime.now(timezone.utc),
            ))
        if field:
            seeds.append(LeaveRequest(
                user_id=field.id, user_name=field.full_name,
                leave_type=LeaveType.SICK,
                start_date=today + timedelta(days=7), end_date=today + timedelta(days=8),
                reason="Visita medica", status=LeaveStatus.PENDING,
            ))
        if hr:
            # HR's own pending request — an admin (or another HR) must approve it.
            seeds.append(LeaveRequest(
                user_id=hr.id, user_name=hr.full_name,
                leave_type=LeaveType.PERSONAL,
                start_date=today + timedelta(days=14), end_date=today + timedelta(days=14),
                reason="Permesso personale", status=LeaveStatus.PENDING,
            ))

        for s in seeds:
            session.add(s)
            print(f"Created leave request for {s.user_name} ({s.status.value})")
        session.commit()


if __name__ == "__main__":
    main()
