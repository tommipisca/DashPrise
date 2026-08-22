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
    # Administration of *people and systems* (user management, access logs,
    # leave review). Deliberately NOT a superset of the others — an admin does
    # not see the operational site/alarm views. The one operational exception
    # is the devices module: in a company this size the network administrator
    # and the IT technician are the same person, so admins take device faults
    # in charge and resolve them (Tommaso, 2026-08-20). Someone who needs both
    # sites and administration keeps two accounts. See CLAUDE.md.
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

    # --- brute-force lockout state (see app/rate_limit.py) ----------------
    # The *temporary* lockout deliberately keeps no state here: it is counted
    # from AccessEvent, so it applies identically to an address that has no
    # account and can't be used to enumerate who works here. Only the
    # escalation to a permanent lock needs a row to hang off, so only that
    # lives on User.
    #
    # failed_lockouts counts CONSECUTIVE temporary lockouts; a successful
    # login resets it to zero. When it reaches
    # rate_limit.LOCKOUTS_BEFORE_PERMANENT, locked_at is stamped and the
    # account stays out until an admin clears it (or scripts/unlock_user.py
    # does, which is the escape hatch for an admin who locked themselves out
    # and so has nobody left to ask).
    failed_lockouts: int = Field(default=0)
    # Null = not permanently locked. Naive UTC, matching AccessEvent.
    locked_at: Optional[datetime] = Field(default=None)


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


class PlantType(str, Enum):
    """What kind of plant a site is.

    A closed set rather than free text: it drives a translated label in the
    UI, and the whole point of the field is that a manager can tell two sites
    apart at a glance. Add a value here and the matching `plant.*` key to BOTH
    translation catalogs.
    """

    GAS_TURBINE = "gas_turbine"
    COMBINED_CYCLE = "combined_cycle"
    COGENERATION = "cogeneration"
    GEOTHERMAL = "geothermal"
    HYDROELECTRIC = "hydroelectric"


class Facility(SQLModel, table=True):
    """A single (simulated) company site.

    Two kinds of field live here and they have different owners:

      * the **status** fields below (status, acknowledged_by, human_held) are
        operational. They are written by app/simulation.py — standing in for
        the company's real status API — and by the humans acting on alarms.
      * the **registry** fields (address through notes) are business data:
        which contract we took on, for which client, where it physically is.
        No monitoring API produces those, so they are entered by a manager
        through app/routers/sites_admin.py, or by scripts/seed_facilities.py
        for a development database). That ownership sits with the manager
        rather than the admin because the admin role is deliberately
        non-operational — see app/site_registry.py.

    Every registry field is optional, so a site can exist before anyone has
    filled its details in, and so an existing database upgrades cleanly. The
    map simply skips a site with no coordinates rather than guessing one.
    """

    id: Optional[int] = Field(default=None, primary_key=True)

    name: str
    region: str = Field(index=True)

    status: FacilityStatus = Field(default=FacilityStatus.HEALTHY)

    # --- registry: where it is ---
    address: Optional[str] = Field(default=None)
    municipality: Optional[str] = Field(default=None)
    province: Optional[str] = Field(default=None)
    # WGS84 degrees. Projected onto the map by app/geo.py; a site missing
    # either value is listed but not plotted. Deliberately nullable rather
    # than defaulting to 0.0, which is a real place off the coast of Africa
    # and would put a marker on a map that claims to be Italy.
    latitude: Optional[float] = Field(default=None)
    longitude: Optional[float] = Field(default=None)

    # --- registry: what it is ---
    plant_type: Optional[PlantType] = Field(default=None)
    capacity_mw: Optional[float] = Field(default=None)
    commissioned_on: Optional[date] = Field(default=None)
    client: Optional[str] = Field(default=None)

    # --- registry: who to call ---
    contact_name: Optional[str] = Field(default=None)
    contact_phone: Optional[str] = Field(default=None)

    # Free-text operational notes about the site itself (access, permits,
    # local quirks) — NOT about a specific episode. An episode's description
    # is Problem.note; keeping them apart means resolving an alarm never
    # touches what is true about the site permanently.
    notes: Optional[str] = Field(default=None)

    # When the company stopped operating this site. None = still active.
    #
    # Sites are decommissioned, never deleted. A finished contract does not
    # unmake what happened at the site, and its Problem history references
    # this row by id without a foreign key, so deleting would leave that log
    # orphaned and unreadable. A decommissioned site drops out of the map,
    # the site list and the simulator, but keeps its detail page and its whole
    # episode history, and can be reinstated.
    #
    # A date rather than a boolean on purpose: it records *when*, which is the
    # part anyone reading the history later actually wants.
    decommissioned_on: Optional[date] = Field(default=None)

    @property
    def is_active(self) -> bool:
        return self.decommissioned_on is None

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

    # Finer-grained than `success`, which stays because the admin log and its
    # tests are built on it. The distinction that MATTERS is failure vs
    # blocked: rate_limit counts only real failures toward a lockout, so that
    # attempts already rejected by a lockout can be recorded for the audit
    # trail without extending the very lockout that rejected them.
    #
    # Nullable with NO default on purpose: rows written before this column
    # existed read back as None, and event_kind() below derives their kind
    # from `success` instead of mislabelling them all as failures.
    kind: Optional[str] = Field(default=None)


def event_kind(event: AccessEvent) -> str:
    """The kind of an access event, tolerating rows predating `kind`."""
    if event.kind:
        return event.kind
    return "success" if event.success else "failure"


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


class DeviceKind(str, Enum):
    """What a shared device *is*. Drives its silhouette in the 3D scene and
    its icon/label in the list — never shape alone, always a text label too.

    Deliberately broader than printers: the module covers every shared piece
    of office equipment people have to find and connect to.
    """

    PRINTER = "printer"
    MFP = "mfp"                # multifunzione: print + scan + copy
    SCANNER = "scanner"
    PLOTTER = "plotter"
    DISPLAY = "display"        # wall-mounted screen / TV
    PROJECTOR = "projector"
    NETWORK = "network"        # access point, switch
    OTHER = "other"


class DeviceStatus(str, Enum):
    """A device's current (simulated) state.

    ATTENTION is "usable, but a human is needed soon" (toner low, lamp hours
    high); ERROR is "not usable right now". The same distinction WARNING and
    ALARM draw for facilities, and for the same reason: they need different
    urgency in the UI but must stay separately reportable.
    """

    ONLINE = "online"
    ATTENTION = "attention"
    ERROR = "error"
    OFFLINE = "offline"


class Room(SQLModel, table=True):
    """One room of the company office, as a box in the 3D scene.

    Geometry is DATA, not a modelled asset: the scene is built procedurally
    from these rows at runtime (see app/static/office3d.js), so moving a wall
    is a number change here rather than a re-export from Blender — and the
    fictional seeded office (scripts/seed_office.py) can later be replaced
    with the company's real floor plan without touching rendering code.

    Metres, with the origin at a corner of the building footprint. x/z are the
    horizontal plane and y is up, matching the Three.js convention so no axis
    juggling is needed in the renderer. `floor` is an integer storey index.
    """

    id: Optional[int] = Field(default=None, primary_key=True)

    name: str
    floor: int = Field(default=0, index=True)

    x: float
    z: float
    width: float       # extent along x
    depth: float       # extent along z
    height: float = Field(default=3.0)


class Device(SQLModel, table=True):
    """A shared device placed in a room.

    x/z are RELATIVE to the room's corner, so moving a room carries its
    devices with it. `mount` ("floor" | "wall" | "ceiling") decides the y
    coordinate in the scene — a projector hangs, a display is on a wall, a
    plotter stands on the ground.

    `room_id` is a soft reference rather than a foreign key, matching the
    pattern used across this codebase (Problem, LeaveRequest, AccessEvent).
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    room_id: int = Field(index=True)

    kind: DeviceKind = Field(default=DeviceKind.PRINTER, index=True)
    name: str
    model: Optional[str] = Field(default=None)

    status: DeviceStatus = Field(default=DeviceStatus.ONLINE, index=True)

    x: float
    z: float
    mount: str = Field(default="floor")   # floor | wall | ceiling

    notes: Optional[str] = Field(default=None)


class DeviceEndpoint(SQLModel, table=True):
    """One "how do I reach this thing" line on a device.

    Rows, not fixed columns: a printer needs a UNC path, an IP and a driver
    name; a projector needs an HDMI input and a room code; an access point
    needs an SSID. Printer-shaped columns on Device would leave every other
    kind carrying nullable fields it never uses.

    `copyable` marks the values worth a copy-to-clipboard button — a network
    path is, a driver name usually isn't.
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    device_id: int = Field(index=True)

    label: str
    value: str
    copyable: bool = Field(default=False)
    sort_order: int = Field(default=0)


class DeviceSupply(SQLModel, table=True):
    """One consumable on a device, as a 0-100 level.

    Same row-not-column trick as DeviceEndpoint: toner K/C/M/Y on a printer,
    roll stock on a plotter, lamp hours on a projector — one table, different
    labels. `unit` carries the human reading ("%", "ore", "m").
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    device_id: int = Field(index=True)

    label: str
    level_pct: int = Field(default=100)
    unit: str = Field(default="%")


class DeviceAccess(SQLModel, table=True):
    """A role allowed to use a device.

    NO rows for a device means EVERYONE may use it — most office devices are
    open, and requiring one row per role for the common case would make both
    the seed and the admin screen needlessly noisy.

    Access is by role, not by department: DashPrise has no departments, and
    inventing them to gate a printer would be speculative scope.
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    device_id: int = Field(index=True)

    role: Role


class DeviceIssue(SQLModel, table=True):
    """One fault episode on a device, from report to resolution.

    A deliberate parallel of Problem: soft reference to the device, name
    fields as snapshots so the log survives a user being deleted, and an open
    issue has resolved_at = None. Unlike Problem there is no simulator-created
    issue — an issue is always raised by a person — hence `reported_by`, which
    has no counterpart there.

    Any role may report. Only an ADMIN takes in charge and resolves: in this
    company the network administrator and the IT technician are the same
    person, while field workers are on industrial sites, not office printers.
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    device_id: int = Field(index=True)

    detected_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc), index=True
    )
    reported_by: str                                   # name snapshot
    note: Optional[str] = Field(default=None)

    assigned_at: Optional[datetime] = Field(default=None)
    assigned_to: Optional[str] = Field(default=None)   # admin name snapshot
    resolved_at: Optional[datetime] = Field(default=None)  # None => still open
    resolved_by: Optional[str] = Field(default=None)
