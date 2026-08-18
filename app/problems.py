"""Problem / attention-episode tracking for the facility detail page.

A facility's current status (Facility.status) drives the live map/list; a
Problem records the *episode* behind a WARNING or an ALARM: when it was
detected, and — for alarms — who took it in charge and when/by whom it was
resolved. `severity` tells the two apart:

  * "warning" — an *attention case*: logged and timed, but never assigned;
  * "alarm"   — a *problem*: assigned to a field worker, then resolved.

Lifecycle, kept in sync with the facility status by record_transition()
(called by the simulator) and by the human acknowledge/assign endpoints:

  * enter WARNING          -> open a warning episode;
  * WARNING -> healthy      -> close it (cleared);
  * WARNING -> ALARM        -> close the warning (escalated=True) AND open an
                               alarm episode;
  * ALARM -> acknowledged   -> assign the alarm episode;
  * alarm state -> healthy  -> close the alarm episode (attributed to the
                               assignee).

There's at most one open episode per facility at a time (a site is in one
status). Name fields are snapshots so the log survives a user being deleted.
"""

from datetime import datetime, timezone

from sqlmodel import Session, select

from .models import Facility, FacilityStatus, Problem

SEVERITY_WARNING = "warning"
SEVERITY_ALARM = "alarm"

_ALARM_STATES = (FacilityStatus.ALARM, FacilityStatus.ALARM_ACKNOWLEDGED)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def open_problem_for(session: Session, facility_id: int):
    """The facility's currently open (unresolved) episode, or None."""
    return session.exec(
        select(Problem)
        .where(Problem.facility_id == facility_id, Problem.resolved_at.is_(None))
        .order_by(Problem.detected_at.desc())
    ).first()


def _open_episode(session: Session, facility, severity):
    if open_problem_for(session, facility.id) is None:
        session.add(Problem(facility_id=facility.id, severity=severity, detected_at=_now()))


def _close_episode(session: Session, facility, *, escalated=False):
    problem = open_problem_for(session, facility.id)
    if problem is not None:
        problem.resolved_at = _now()
        problem.escalated = escalated
        if not escalated:  # a genuinely resolved problem is attributed to its handler
            problem.resolved_by = problem.assigned_to or facility.acknowledged_by
        session.add(problem)
    return problem


def ensure_open_problem(session: Session, facility, severity=SEVERITY_ALARM):
    """Return the facility's open episode, creating one (of `severity`) if none
    exists. The human alarm-handling paths use the default (alarm)."""
    problem = open_problem_for(session, facility.id)
    if problem is None:
        problem = Problem(facility_id=facility.id, severity=severity, detected_at=_now())
        session.add(problem)
    return problem


def assign_open_problem(session: Session, facility, assignee_name):
    """Take the open alarm episode in charge under `assignee_name`."""
    problem = ensure_open_problem(session, facility, SEVERITY_ALARM)
    if problem.assigned_to != assignee_name:
        problem.assigned_to = assignee_name
        problem.assigned_at = _now()
        session.add(problem)
    return problem


def resolve_open_problem(session: Session, facility):
    """Close the open episode, attributing it to whoever was assigned."""
    return _close_episode(session, facility, escalated=False)


def close_open_problem(session: Session, facility, *, resolved_by=None, note=None):
    """Close the open episode from a *human* action (a field worker resolving an
    alarm they hold, or completing an attention case). Unlike the simulator's
    automatic `_close_episode`, this attributes the closure to the acting person
    (`resolved_by`) and can attach a closing `note`/comment in the same step.

    Falls back to the assignee/acknowledger when `resolved_by` is omitted, so it
    stays correct even if a caller doesn't pass an explicit name. Returns the
    closed Problem, or None if there was no open episode (idempotent no-op)."""
    problem = open_problem_for(session, facility.id)
    if problem is None:
        return None
    if note is not None:
        problem.note = note.strip() or None
    problem.resolved_at = _now()
    problem.escalated = False
    problem.resolved_by = resolved_by or problem.assigned_to or facility.acknowledged_by
    session.add(problem)
    return problem


def record_transition(session: Session, facility, old_status, new_status):
    """Keep the episode log in sync with a facility status change. Called by
    the simulator for every automatic change; the human acknowledge/assign
    endpoints call assign_open_problem directly."""
    W = FacilityStatus.WARNING
    A = FacilityStatus.ALARM
    K = FacilityStatus.ALARM_ACKNOWLEDGED
    H = FacilityStatus.HEALTHY

    if new_status == W and old_status != W:
        _open_episode(session, facility, SEVERITY_WARNING)
    elif old_status == W and new_status == A:
        _close_episode(session, facility, escalated=True)  # attention -> problem
        _open_episode(session, facility, SEVERITY_ALARM)
    elif old_status == W and new_status == H:
        _close_episode(session, facility)  # attention cleared
    elif new_status == A and old_status not in _ALARM_STATES:
        _open_episode(session, facility, SEVERITY_ALARM)  # HEALTHY -> ALARM (robustness)
    elif new_status == K:
        assign_open_problem(session, facility, facility.acknowledged_by)
    elif new_status == H and old_status in _ALARM_STATES:
        _close_episode(session, facility)  # problem resolved


def problems_for(session: Session, facility_id: int, limit: int = 50, severity=None):
    """A facility's episodes, newest first, optionally filtered by severity."""
    query = select(Problem).where(Problem.facility_id == facility_id)
    if severity is not None:
        query = query.where(Problem.severity == severity)
    return session.exec(
        query.order_by(Problem.detected_at.desc(), Problem.id.desc()).limit(limit)
    ).all()


def backfill_open_problems(session: Session):
    """Open an episode for any facility currently in a warning/alarm state that
    lacks one — so states predating this feature (or in an existing dev DB)
    show up right away. Idempotent; runs once at startup (main.py lifespan)."""
    facilities = session.exec(
        select(Facility).where(
            Facility.status.in_((FacilityStatus.WARNING, *_ALARM_STATES))
        )
    ).all()
    for facility in facilities:
        severity = (
            SEVERITY_WARNING if facility.status == FacilityStatus.WARNING else SEVERITY_ALARM
        )
        problem = ensure_open_problem(session, facility, severity)
        if (
            facility.status == FacilityStatus.ALARM_ACKNOWLEDGED
            and problem.assigned_to is None
            and facility.acknowledged_by
        ):
            problem.assigned_to = facility.acknowledged_by
            problem.assigned_at = _now()
            session.add(problem)
    session.commit()
