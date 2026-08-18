"""Unit tests for the problem (alarm-episode) lifecycle (app/problems.py)."""

import pytest
from sqlmodel import Session, SQLModel, create_engine

from app.models import Facility, FacilityStatus, Problem  # noqa: F401 (register tables)
from app.problems import (
    assign_open_problem,
    close_open_problem,
    ensure_open_problem,
    open_problem_for,
    problems_for,
    record_transition,
    resolve_open_problem,
)
from app.simulation import selectable_facilities


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _facility(session, status=FacilityStatus.HEALTHY, acknowledged_by=None):
    f = Facility(name="Piemonte — Site 1", region="Piemonte",
                 status=status, acknowledged_by=acknowledged_by)
    session.add(f)
    session.commit()
    session.refresh(f)
    return f


def test_no_open_problem_by_default(session):
    f = _facility(session)
    assert open_problem_for(session, f.id) is None


def test_ensure_is_idempotent_while_open(session):
    f = _facility(session)
    p1 = ensure_open_problem(session, f); session.commit()
    p2 = ensure_open_problem(session, f)
    assert p1.id == p2.id


def test_assign_sets_assignee(session):
    f = _facility(session)
    p = assign_open_problem(session, f, "Franco Field"); session.commit()
    assert p.assigned_to == "Franco Field"
    assert p.assigned_at is not None


def test_resolve_attributes_to_assignee(session):
    f = _facility(session)
    assign_open_problem(session, f, "Franco Field"); session.commit()
    resolve_open_problem(session, f); session.commit()
    assert open_problem_for(session, f.id) is None
    latest = problems_for(session, f.id)[0]
    assert latest.resolved_by == "Franco Field"
    assert latest.resolved_at is not None


def test_full_cycle_via_record_transition(session):
    f = _facility(session)
    record_transition(session, f, FacilityStatus.WARNING, FacilityStatus.ALARM)
    session.commit()
    assert open_problem_for(session, f.id) is not None  # detected

    f.acknowledged_by = "Sim Responder"  # the simulator attributes a responder
    record_transition(session, f, FacilityStatus.ALARM, FacilityStatus.ALARM_ACKNOWLEDGED)
    session.commit()
    assert open_problem_for(session, f.id).assigned_to == "Sim Responder"  # in charge

    record_transition(session, f, FacilityStatus.ALARM_ACKNOWLEDGED, FacilityStatus.HEALTHY)
    session.commit()
    assert open_problem_for(session, f.id) is None  # resolved
    assert problems_for(session, f.id)[0].resolved_by == "Sim Responder"


def test_warning_opens_and_clears_a_warning_episode(session):
    f = _facility(session)
    record_transition(session, f, FacilityStatus.HEALTHY, FacilityStatus.WARNING)
    session.commit()
    open_ep = open_problem_for(session, f.id)
    assert open_ep is not None and open_ep.severity == "warning"

    record_transition(session, f, FacilityStatus.WARNING, FacilityStatus.HEALTHY)
    session.commit()
    assert open_problem_for(session, f.id) is None
    latest = problems_for(session, f.id, severity="warning")[0]
    assert latest.resolved_at is not None and latest.escalated is False


def test_warning_escalates_to_alarm(session):
    f = _facility(session)
    record_transition(session, f, FacilityStatus.HEALTHY, FacilityStatus.WARNING)
    session.commit()
    record_transition(session, f, FacilityStatus.WARNING, FacilityStatus.ALARM)
    session.commit()
    # the warning closes as escalated, and a fresh alarm episode is open
    warning = problems_for(session, f.id, severity="warning")[0]
    assert warning.resolved_at is not None and warning.escalated is True
    open_ep = open_problem_for(session, f.id)
    assert open_ep is not None and open_ep.severity == "alarm"


def test_problems_for_severity_filter(session):
    f = _facility(session)
    record_transition(session, f, FacilityStatus.HEALTHY, FacilityStatus.WARNING); session.commit()
    record_transition(session, f, FacilityStatus.WARNING, FacilityStatus.HEALTHY); session.commit()
    record_transition(session, f, FacilityStatus.HEALTHY, FacilityStatus.ALARM); session.commit()
    assert len(problems_for(session, f.id, severity="warning")) == 1
    assert len(problems_for(session, f.id, severity="alarm")) == 1
    assert len(problems_for(session, f.id)) == 2


def test_close_open_problem_attributes_actor_and_note(session):
    # A field worker resolving an alarm they hold: the closure is attributed to
    # THEM (not just the assignee) and the closing comment is saved in one step.
    f = _facility(session, status=FacilityStatus.ALARM_ACKNOWLEDGED)
    assign_open_problem(session, f, "Franco Field"); session.commit()
    closed = close_open_problem(session, f, resolved_by="Franco Field",
                                note="  Sostituito il cuscinetto  ")
    session.commit()
    assert open_problem_for(session, f.id) is None
    assert closed.resolved_by == "Franco Field"
    assert closed.resolved_at is not None
    assert closed.escalated is False
    assert closed.note == "Sostituito il cuscinetto"  # trimmed


def test_close_open_problem_completes_a_warning(session):
    # Completing an attention case (warning): closed as cleared, attributed to
    # the technician, and never marked escalated.
    f = _facility(session, status=FacilityStatus.WARNING)
    record_transition(session, f, FacilityStatus.HEALTHY, FacilityStatus.WARNING)
    session.commit()
    close_open_problem(session, f, resolved_by="Franco Field"); session.commit()
    latest = problems_for(session, f.id, severity="warning")[0]
    assert latest.resolved_by == "Franco Field"
    assert latest.escalated is False


def test_close_open_problem_is_noop_without_open_episode(session):
    f = _facility(session)
    assert close_open_problem(session, f, resolved_by="Franco Field") is None


def test_close_open_problem_blank_note_clears_it(session):
    f = _facility(session, status=FacilityStatus.ALARM)
    ensure_open_problem(session, f); session.commit()
    close_open_problem(session, f, resolved_by="Franco Field", note="   ")
    session.commit()
    assert problems_for(session, f.id)[0].note is None


def test_simulator_skips_human_held_facilities(session):
    free = _facility(session, status=FacilityStatus.ALARM)
    held = _facility(session, status=FacilityStatus.ALARM_ACKNOWLEDGED)
    held.human_held = True
    session.add(held); session.commit()
    selectable = selectable_facilities([free, held])
    assert free in selectable
    assert held not in selectable


def test_history_newest_first(session):
    f = _facility(session)
    ensure_open_problem(session, f); session.commit()
    resolve_open_problem(session, f); session.commit()   # first episode, closed
    ensure_open_problem(session, f); session.commit()    # second episode, open
    history = problems_for(session, f.id)
    assert len(history) == 2
    assert history[0].resolved_at is None                # newest (open) first
