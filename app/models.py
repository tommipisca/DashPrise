"""Database models for DashPrise.

User: DashPrise is an internal company tool, not a public product —
there's no self-registration. Accounts are meant to be created by an
admin/manager (see scripts/seed_users.py for a development-time stand-in
for that), and every account has exactly one role that determines which
dashboard views it can see.

Facility: the first real module (see README roadmap) — a site status
feed. Today its statuses are driven entirely by app/simulation.py's
random background task; in production that same feed is designed to be
swapped for the company's real status API (the simulator is a stand-in
for that source, not a permanent boundary). The one thing that IS a
permanent boundary — see the README's "A note on scope" section — is
that DashPrise stays a visualization/aggregation layer: it may mirror
authoritative monitoring/alarm systems, but must never be positioned as
or relied on as the certified safety system itself.
"""

from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from sqlmodel import Field, SQLModel


class Role(str, Enum):
    """Who's using DashPrise, broadly. Matches the three groups the
    platform's dashboards are designed around (see README): people who
    manage projects/sites, office staff (e.g. design/engineering), and
    field workers who go on-site for installation/maintenance work.

    Subclassing `str` alongside `Enum` (rather than a plain Enum) means
    values serialize as plain strings ("manager", not "Role.MANAGER") in
    both the database and any JSON responses, without extra work.
    """

    MANAGER = "manager"
    STAFF = "staff"
    FIELD_WORKER = "field_worker"
    # Administration only (user management now; system settings / access logs
    # later). Deliberately NOT a superset of the others — an admin does not
    # see the operational views (sites/alarms). Someone who needs both keeps
    # two accounts. See CLAUDE.md.
    ADMIN = "admin"


class User(SQLModel, table=True):
    """A DashPrise account. `table=True` is what tells SQLModel this
    class is also a database table, not just a validation schema."""

    id: Optional[int] = Field(default=None, primary_key=True)

    email: str = Field(unique=True, index=True)
    full_name: str

    # Never store a plain-text password — only its bcrypt hash (see
    # app/auth.py's hash_password()/verify_password()).
    hashed_password: str

    role: Role


class FacilityStatus(str, Enum):
    """A site's current (simulated) state.

    WARNING and ALARM_ACKNOWLEDGED are deliberately shown with the same
    colour in the UI (yellow) — both mean "needs attention but someone
    already knows about it," as opposed to ALARM (red: needs attention
    and nobody's on it yet). They're kept as distinct enum values rather
    than collapsed into one, though, so the facility list can still show
    which one it actually is in text/tooltip.
    """

    HEALTHY = "healthy"
    WARNING = "warning"
    ALARM = "alarm"
    ALARM_ACKNOWLEDGED = "alarm_acknowledged"


class Facility(SQLModel, table=True):
    """A single (simulated) company site."""

    id: Optional[int] = Field(default=None, primary_key=True)

    name: str
    region: str = Field(index=True)

    status: FacilityStatus = Field(default=FacilityStatus.HEALTHY)

    # Set when an alarm is taken in charge: either a field worker
    # acknowledging via POST /facilities/{id}/acknowledge, or the
    # simulator standing in for one (see app/simulation.py). Cleared once
    # the facility leaves the acknowledged state (resolved to healthy).
    # Not a foreign key on purpose — this is a simulated demo feature, and
    # storing just the name keeps the acknowledge flow simple without
    # needing a join for the common case of just displaying it.
    acknowledged_by: Optional[str] = Field(default=None)


class AccessEvent(SQLModel, table=True):
    """One login attempt — successful or not — for the admin access log.

    Deliberately NOT a foreign key on `user_id`: this is an audit trail and
    must survive the referenced user being deleted, so the `email` is stored
    as a snapshot and `user_id` is only a soft reference (set on success,
    None on a failed attempt where there may be no matching account).
    """

    id: Optional[int] = Field(default=None, primary_key=True)

    # Timezone-aware UTC. Indexed because the log view always orders by it.
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc), index=True
    )

    email: str          # the address entered (attempted on failure)
    success: bool       # True = signed in, False = rejected
    user_id: Optional[int] = Field(default=None)  # soft ref, set on success
    ip: Optional[str] = Field(default=None)
