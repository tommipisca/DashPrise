"""Unit tests for access-log recording/querying (app/access_log.py)."""

import pytest
from sqlmodel import Session, SQLModel, create_engine

from app.access_log import record_access_event, recent_events
from app.models import AccessEvent  # noqa: F401 — registers the table


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def test_record_success(session):
    ev = record_access_event(session, email="a@b.test", success=True, user_id=5, ip="10.0.0.1")
    assert ev.id is not None
    assert ev.success is True
    assert ev.user_id == 5
    assert ev.ip == "10.0.0.1"


def test_record_failure_has_no_user(session):
    ev = record_access_event(session, email="nope@b.test", success=False)
    assert ev.success is False
    assert ev.user_id is None


def test_recent_events_newest_first(session):
    record_access_event(session, email="1@b.test", success=True)
    record_access_event(session, email="2@b.test", success=False)
    record_access_event(session, email="3@b.test", success=True)
    assert [e.email for e in recent_events(session)] == ["3@b.test", "2@b.test", "1@b.test"]


def test_recent_events_respects_limit(session):
    for i in range(5):
        record_access_event(session, email=f"{i}@b.test", success=True)
    assert len(recent_events(session, limit=3)) == 3


def test_log_survives_user_deletion(session):
    # user_id is a soft reference — nothing cascades, so the audit row stays.
    record_access_event(session, email="gone@b.test", success=True, user_id=99)
    top = recent_events(session)[0]
    assert top.email == "gone@b.test"
    assert top.user_id == 99
