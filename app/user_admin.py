"""Helpers for the admin user-management module.

The security-critical rules live here as small, database- or field-level
functions that are easy to unit-test in isolation, rather than being buried
in the route handlers (routers/admin.py). Two invariants matter most:

  * an admin must never delete their own account, and
  * the *last* admin must never be deletable or demotable — otherwise the
    system could be left with no one able to administer it.

The self-deletion check is a trivial id comparison done in the route; the
last-admin check needs the database and lives here.
"""

from sqlmodel import Session, select

from .models import Role, User

MIN_PASSWORD_LENGTH = 8


def count_admins(session: Session) -> int:
    """How many accounts currently hold the ADMIN role."""
    return len(session.exec(select(User).where(User.role == Role.ADMIN)).all())


def is_last_admin(session: Session, user: User) -> bool:
    """True if `user` is an admin and the only one left, so removing or
    demoting them would leave the system with no administrator."""
    return user.role == Role.ADMIN and count_admins(session) <= 1


def validate_user_fields(email, full_name, password, *, password_required):
    """Field-level validation independent of the database. Returns a list of
    translation keys for whatever is wrong (empty list = valid). Email
    uniqueness is checked separately against the DB by the caller, since it
    needs a query. On edit, a blank password means "keep the current one",
    so it's only validated when required (create) or actually provided.
    """
    errors = []

    email = (email or "").strip()
    if not email:
        errors.append("admin.error_email_required")
    elif "@" not in email:
        errors.append("admin.error_email_invalid")

    if not (full_name or "").strip():
        errors.append("admin.error_name_required")

    if password_required or password:
        if len(password or "") < MIN_PASSWORD_LENGTH:
            errors.append("admin.error_password_short")

    return errors
