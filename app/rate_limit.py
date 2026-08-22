"""Login brute-force protection.

DashPrise holds attendance, leave and per-employee data, so an unlimited
password-guessing loop against /login is the cheapest way in. bcrypt already
makes each guess slow (see app/auth.py), which raises the cost of an attack
but never stops one. This module stops it.

Two limits run in parallel, because they catch different attacks:

  * per email — 5 failures in 15 minutes locks that address for 15 minutes.
    Stops someone grinding one account.
  * per IP — 20 failures in 15 minutes locks that source for 15 minutes.
    Stops the spray: one common password tried against twenty different
    company addresses, which never trips the per-email limit at all.

**The temporary lockout is stateless on purpose.** It is counted from
AccessEvent rows rather than from a counter on User, which means it applies
identically to an address that has no account. That matters more than it
looks: routers/auth.py already returns one identical error message for
"no such account" and "wrong password", and auth.dummy_verify() equalises
their timing, all so nobody can discover which company addresses have
accounts. A lockout that only ever fired for real accounts would hand that
same information straight back — "this address locks out, therefore it
exists". Counting attempts by the *submitted* address closes that.

Escalation is the one part that does need state, and only for real accounts:
two consecutive lockouts stamp User.locked_at and the account stays out until
an admin clears it. Tommaso asked for permanent-until-admin rather than a
long auto-expiring lock, and in a small company that is the better trade:
the damage of a malicious lockout is bounded by how fast the admin answers
(minutes), not by a fixed timer (hours). The corresponding risk — the last
admin locking themselves out with nobody left to ask — is covered by
scripts/unlock_user.py.

Timestamps here are **naive UTC**. SQLite silently drops tzinfo on write, so
values read back are naive; mixing the two raises TypeError on comparison.
Normalising at the boundary (see _naive_utc) keeps that out of the rest of
the module.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlmodel import Session, select

from .models import AccessEvent, User

# --- policy ---------------------------------------------------------------
# Deliberately module-level constants rather than settings: they are tuned
# once for a company of this size, and the tests import them so that changing
# a threshold can never silently invalidate a test that hardcoded the old one.

EMAIL_MAX_FAILURES = 5
EMAIL_WINDOW = timedelta(minutes=15)

IP_MAX_FAILURES = 20
IP_WINDOW = timedelta(minutes=15)

# Consecutive temporary lockouts before an account is locked until an admin
# intervenes. Raising this to a very large number is all it takes to go back
# to purely temporary lockouts, if that ever turns out to be the right call.
LOCKOUTS_BEFORE_PERMANENT = 2

# AccessEvent.kind values. FAILURE is a genuine wrong-password/no-such-account
# attempt and is the ONLY kind that counts toward a lockout. BLOCKED is an
# attempt the lockout already rejected: recorded so the admin can see an
# attack in progress, uncounted so a persistent attacker cannot keep their
# victim locked out indefinitely — and so the window can actually lapse,
# without which a second lockout could never occur and the escalation would
# be unreachable.
KIND_FAILURE = "failure"
KIND_SUCCESS = "success"
KIND_BLOCKED = "blocked"
KIND_UNLOCK = "unlock"

# Translation keys, resolved in the template by t() (see app/templating.py).
MESSAGE_TEMPORARY = "login.error_locked"
MESSAGE_PERMANENT = "login.error_locked_permanent"


@dataclass(frozen=True)
class LoginBlock:
    """Why a login attempt was refused before the password was even checked.

    `reason` is for the audit trail and the tests, never for the user: the
    message shown is always message_key, which does not distinguish an
    address that exists from one that does not.
    """

    reason: str                            # "email" | "ip" | "permanent"
    message_key: str
    retry_after_minutes: Optional[int]     # None when permanent
    permanent: bool = False


def _naive_utc(moment: Optional[datetime] = None) -> datetime:
    """Now (or the given instant) as naive UTC, matching what SQLite stores."""
    if moment is None:
        moment = datetime.now(timezone.utc)
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def _last_unlock(session: Session, email: str) -> Optional[datetime]:
    """When this address was last unlocked by an admin, if ever.

    An unlock acts as a BARRIER on the failure count: everything before it is
    forgiven, everything after it still counts. Without this, clearing the
    permanent lock left the account shut out anyway by the temporary window —
    the very failures the admin had just forgiven — so "unlocked" meant
    "unlocked in fifteen minutes", which is exactly the delay the admin was
    called to avoid.

    Implemented as a barrier rather than by deleting or rewriting the old
    events, because those events are an audit trail: what happened must stay
    readable in the log even once it no longer counts.
    """
    event = session.exec(
        select(AccessEvent)
        .where(AccessEvent.email == email, AccessEvent.kind == KIND_UNLOCK)
        .order_by(AccessEvent.timestamp.desc(), AccessEvent.id.desc())
    ).first()
    return event.timestamp if event else None


def _count_failures(session: Session, *, since: datetime,
                    email: Optional[str] = None,
                    ip: Optional[str] = None,
                    after: Optional[datetime] = None) -> int:
    """Genuine failures since `since`, filtered by email or IP.

    `since` is inclusive (the sliding window); `after` is EXCLUSIVE and is the
    unlock barrier. The distinction is not pedantry: an unlock and the
    failures it forgives can land in the same instant — always in tests, and
    possible in production within one millisecond — and an inclusive barrier
    would then leave the account locked by the very attempts just forgiven.

    Counting is done in SQL rather than in Python so an aged database with a
    long access log does not get pulled into memory on every login attempt —
    AccessEvent.timestamp is indexed precisely for this.
    """
    query = select(AccessEvent).where(
        AccessEvent.timestamp >= since,
        AccessEvent.success == False,  # noqa: E712 — SQL comparison, not Python
    )
    if after is not None:
        query = query.where(AccessEvent.timestamp > after)
    if email is not None:
        query = query.where(AccessEvent.email == email)
    if ip is not None:
        query = query.where(AccessEvent.ip == ip)

    # kind is NULL on rows written before the column existed; those were all
    # real failures (success==False is already filtered above), so they count.
    return sum(
        1 for event in session.exec(query)
        if event.kind in (None, KIND_FAILURE)
    )


def check_login_allowed(session: Session, *, email: str, ip: Optional[str],
                        user: Optional[User],
                        now: Optional[datetime] = None) -> Optional[LoginBlock]:
    """Whether this login attempt may proceed to the password check.

    Returns None to allow, or a LoginBlock describing the refusal. Call this
    BEFORE verifying the password, so that a correct password cannot get into
    a locked account.

    `user` may be None (no such address) — that is not an error and must not
    change the outcome of the two windowed checks.
    """
    now = _naive_utc(now)

    # Permanent first: it outranks any window, and unlike the windows it
    # cannot lapse on its own.
    if user is not None and user.locked_at is not None:
        return LoginBlock(
            reason="permanent",
            message_key=MESSAGE_PERMANENT,
            retry_after_minutes=None,
            permanent=True,
        )

    # An admin unlock forgives every failure before it. Applied to the
    # per-EMAIL count only — unlocking one victim must not also hand the
    # attacking source a fresh budget to spend on everyone else.
    if _count_failures(session, since=now - EMAIL_WINDOW, email=email,
                       after=_last_unlock(session, email)) >= EMAIL_MAX_FAILURES:
        return LoginBlock(
            reason="email",
            message_key=MESSAGE_TEMPORARY,
            retry_after_minutes=int(EMAIL_WINDOW.total_seconds() // 60),
        )

    # A null IP means request.client was None. Those attempts must NOT share
    # one bucket, or a single unattributable client would lock out every other
    # unattributable client — so the IP limit simply does not apply.
    if ip is not None and _count_failures(
            session, since=now - IP_WINDOW, ip=ip) >= IP_MAX_FAILURES:
        return LoginBlock(
            reason="ip",
            message_key=MESSAGE_TEMPORARY,
            retry_after_minutes=int(IP_WINDOW.total_seconds() // 60),
        )

    return None


def note_failed_attempt(session: Session, *, email: str, ip: Optional[str],
                        user: Optional[User],
                        now: Optional[datetime] = None) -> bool:
    """Record the consequences of a genuine failed attempt.

    Call this AFTER the failure has been written to the access log, so the
    attempt itself is included in the count. Returns True when this failure
    was the one that tripped the per-email lockout.

    Escalation is applied here rather than in check_login_allowed because it
    is a state change: checks stay read-only, which is what lets the login
    route call the check on every request without side effects.
    """
    now = _naive_utc(now)

    # Same unlock barrier as check_login_allowed, and for a sharper reason:
    # without it the first mistyped password after an unlock would count the
    # already-forgiven failures, trip the lockout instantly, and — since the
    # streak also survives — escalate straight back to a permanent lock.
    tripped = _count_failures(
        session, since=now - EMAIL_WINDOW, email=email,
        after=_last_unlock(session, email)) >= EMAIL_MAX_FAILURES
    if not tripped:
        return False

    # Nothing to persist for an address with no account. The temporary
    # lockout still applies to it (it is counted from the log, not from
    # here), which is what keeps the two cases indistinguishable.
    if user is None:
        return True

    user.failed_lockouts += 1
    if user.failed_lockouts >= LOCKOUTS_BEFORE_PERMANENT:
        user.locked_at = now
    session.add(user)
    session.commit()
    return True


def note_successful_login(session: Session, user: User) -> None:
    """Clear the consecutive-lockout count. "Consecutive" is defined by this
    reset: proving you know the password ends the streak."""
    if user.failed_lockouts:
        user.failed_lockouts = 0
        session.add(user)
        session.commit()


def unlock(session: Session, user: User, *, unlocked_by: str,
           now: Optional[datetime] = None) -> None:
    """Lift a permanent lock and reset the streak, recording who did it.

    The audit row is written with the *locked-out* user's email so it lines
    up with that account's other events in the log; `unlocked_by` identifies
    the admin. Used by the admin screen and by scripts/unlock_user.py.

    That row is not only a record: _last_unlock() reads it back as the
    barrier that stops already-forgiven failures from counting, which is what
    makes the account usable immediately rather than after the window lapses.
    """
    user.locked_at = None
    user.failed_lockouts = 0
    session.add(user)
    session.add(AccessEvent(
        email=user.email,
        success=True,
        user_id=user.id,
        ip=None,
        kind=KIND_UNLOCK,
        timestamp=_naive_utc(now),
    ))
    session.commit()


def locked_users(session: Session) -> list[User]:
    """Every permanently locked account, for the admin screen."""
    return list(session.exec(
        select(User).where(User.locked_at.is_not(None)).order_by(User.email)
    ))
