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

from datetime import date, datetime, time, timezone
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
    # Human Resources: administers people-data — employee leave (ferie) and
    # complaints (reclami). Like ADMIN, a separate, non-operational role with
    # its own landing (no sites/alarms views); its modules are on the roadmap
    # (currently coming-soon cards). Someone who needs both keeps two accounts.
    HR = "hr"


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

    # Weekly work schedule — drives the manager's "employee status" view,
    # where availability is COMPUTED from it (see app/availability.py) rather
    # than set by hand. work_days is a CSV of weekday numbers (Mon=0 .. Sun=6,
    # matching date.weekday()); work_start/work_end are the daily on-shift
    # window (interpreted in the company timezone). Future: approved leave
    # will also factor into availability — compute_availability() is the one
    # place that changes when it does.
    work_days: str = Field(default="0,1,2,3,4")
    work_start: time = Field(default=time(9, 0))
    work_end: time = Field(default=time(17, 0))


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

    # True while a *real* human (a field worker taking ownership, or a
    # manager assigning one) is handling this site's alarm — as opposed to
    # the simulator's own stand-in acknowledgements. The simulator skips
    # human-held sites entirely (see app/simulation.py), so an alarm a real
    # technician took in charge isn't auto-resolved out from under them: it
    # stays put until that human marks it resolved. Cleared on manual
    # resolution/completion (facility returns to healthy).
    human_held: bool = Field(default=False)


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


class Problem(SQLModel, table=True):
    """One WARNING or ALARM episode at a facility, tracked from detection to
    resolution for the site detail page's logs (see app/problems.py).

    `severity` is "warning" (an attention case — logged, not assigned) or
    "alarm" (a problem — assigned and resolved by someone). `escalated` marks
    a warning that turned into an alarm. Soft-links to the facility by id
    (facilities aren't deleted); an *open* episode has resolved_at = None.
    assigned_to / resolved_by are name snapshots (like
    Facility.acknowledged_by) so the log survives a user being deleted.
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    facility_id: int = Field(index=True)

    detected_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc), index=True
    )
    assigned_at: Optional[datetime] = Field(default=None)
    assigned_to: Optional[str] = Field(default=None)   # field worker taken in charge
    resolved_at: Optional[datetime] = Field(default=None)  # None => still open
    resolved_by: Optional[str] = Field(default=None)

    severity: str = Field(default="alarm", index=True)  # "warning" | "alarm"
    escalated: bool = Field(default=False)  # a warning that became an alarm
    note: Optional[str] = Field(default=None)  # free-text description of the episode


class LeaveType(str, Enum):
    """The kind of absence a leave request is for."""

    VACATION = "vacation"   # ferie
    SICK = "sick"           # malattia
    PERSONAL = "personal"   # permesso


class LeaveStatus(str, Enum):
    """Where a leave request is in its review lifecycle."""

    PENDING = "pending"     # awaiting HR/admin review
    APPROVED = "approved"
    REJECTED = "rejected"


class LeaveRequest(SQLModel, table=True):
    """One employee's request for time off, reviewed by HR or an admin.

    Any role can file one (everyone's an employee); HR and admins approve or
    reject them — but never their *own* (conflict of interest; see app/leave.py's
    can_review). An APPROVED request covering the current date makes the person
    unavailable in the employee-status view (see app/availability.py).

    `user_id` is a soft reference (not an FK) and `user_name` is a snapshot, so
    the record survives the user being deleted — same pattern as Problem /
    AccessEvent. `LeaveRequest` is a brand-new table, so create_all makes it;
    no column migration needed.
    """

    id: Optional[int] = Field(default=None, primary_key=True)

    user_id: int = Field(index=True)   # requester; soft ref (also used for availability)
    user_name: str                     # snapshot of the requester's name

    leave_type: LeaveType = Field(default=LeaveType.VACATION)
    start_date: date
    end_date: date
    reason: Optional[str] = Field(default=None)

    status: LeaveStatus = Field(default=LeaveStatus.PENDING, index=True)
    reviewed_by: Optional[str] = Field(default=None)   # HR/admin name snapshot
    reviewed_at: Optional[datetime] = Field(default=None)

    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc), index=True
    )
