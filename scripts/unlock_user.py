"""Lift a brute-force lock on an account from the command line.

This exists for exactly one situation, and it is not a hypothetical: the
brute-force protection escalates to a lock that only an admin can clear
(app/rate_limit.py), so if the last remaining admin gets locked out there is
nobody left inside the app who can clear it. Whoever has shell access to the
server does — that's this script.

It is NOT a development convenience like seed_users.py. Anyone who can run it
can restore access to any account, which is the same power as owning the
database file it edits; that is the intended bar, not a gap.

Usage (with the venv activated, from the project root):
    python scripts/unlock_user.py someone@company.example
    python scripts/unlock_user.py --list

Unlocking is recorded in the access log, same as an unlock done from the
admin screen, so the action is never invisible.
"""

import argparse
import sys
from pathlib import Path

# Allows `python scripts/unlock_user.py` to import the `app` package
# without needing to install it or set PYTHONPATH manually.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session, select

from app import rate_limit
from app.database import engine
from app.models import User


def list_locked(session) -> int:
    locked = rate_limit.locked_users(session)
    if not locked:
        print("No locked accounts.")
        return 0
    print(f"{len(locked)} locked account(s):")
    for user in locked:
        print(f"  {user.email}  ({user.full_name}, {user.role.value})"
              f"  locked at {user.locked_at:%Y-%m-%d %H:%M} UTC")
    return 0


def unlock_email(session, email: str) -> int:
    user = session.exec(select(User).where(User.email == email)).first()
    if user is None:
        # Not a security boundary here — you already have shell access — so
        # unlike the login form this says plainly what went wrong.
        print(f"No account with email {email!r}.", file=sys.stderr)
        return 1
    if user.locked_at is None:
        print(f"{email} is not locked; nothing to do.")
        return 0

    rate_limit.unlock(session, user, unlocked_by="scripts/unlock_user.py")
    print(f"Unlocked {email}. They can sign in again immediately.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("email", nargs="?", help="address of the account to unlock")
    parser.add_argument("--list", action="store_true",
                        help="show every locked account and exit")
    args = parser.parse_args()

    if not args.list and not args.email:
        parser.error("give an email address, or --list")

    with Session(engine) as session:
        if args.list:
            return list_locked(session)
        return unlock_email(session, args.email)


if __name__ == "__main__":
    raise SystemExit(main())
