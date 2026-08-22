"""Unit tests for login brute-force protection (app/rate_limit.py).

Everything runs against a throwaway in-memory database. Time is injected
(`now=`) rather than slept through, so the window tests are deterministic.

The single most important property under test is *indistinguishability*: a
brute-force attempt against an address that has no account must be blocked
exactly like one against a real account, or the lockout itself becomes an
account-enumeration oracle — undoing what auth.dummy_verify() protects.
"""

from datetime import datetime, timedelta

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from app import rate_limit
from app.models import AccessEvent, Role, User

NOW = datetime(2026, 8, 22, 12, 0, 0)


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _user(session, email="real@x.test", role=Role.MANAGER):
    user = User(email=email, full_name="Test", hashed_password="x", role=role)
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _failures(session, n, *, email="real@x.test", ip="10.0.0.1", at=NOW,
              kind=rate_limit.KIND_FAILURE):
    """Record n attempts of the given kind, all at the same instant."""
    for _ in range(n):
        session.add(AccessEvent(email=email, success=False, ip=ip,
                                timestamp=at, kind=kind))
    session.commit()


# --- the per-email window -------------------------------------------------

def test_no_failures_is_allowed(session):
    user = _user(session)
    assert rate_limit.check_login_allowed(
        session, email=user.email, ip="10.0.0.1", user=user, now=NOW) is None


def test_below_threshold_is_allowed(session):
    user = _user(session)
    _failures(session, rate_limit.EMAIL_MAX_FAILURES - 1)
    assert rate_limit.check_login_allowed(
        session, email=user.email, ip="10.0.0.1", user=user, now=NOW) is None


def test_threshold_reached_blocks(session):
    user = _user(session)
    _failures(session, rate_limit.EMAIL_MAX_FAILURES)
    block = rate_limit.check_login_allowed(
        session, email=user.email, ip="10.0.0.1", user=user, now=NOW)
    assert block is not None
    assert block.reason == "email"
    assert block.permanent is False


def test_failures_outside_the_window_do_not_count(session):
    user = _user(session)
    stale = NOW - rate_limit.EMAIL_WINDOW - timedelta(seconds=1)
    _failures(session, rate_limit.EMAIL_MAX_FAILURES, at=stale)
    assert rate_limit.check_login_allowed(
        session, email=user.email, ip="10.0.0.1", user=user, now=NOW) is None


def test_blocked_attempts_do_not_feed_the_counter(session):
    """Attempts rejected by the lockout are recorded for the audit log but
    must not extend the lockout, or a persistent attacker would keep their
    own victim locked out forever and the escalation could never fire."""
    user = _user(session)
    _failures(session, rate_limit.EMAIL_MAX_FAILURES * 3,
              kind=rate_limit.KIND_BLOCKED)
    assert rate_limit.check_login_allowed(
        session, email=user.email, ip="10.0.0.1", user=user, now=NOW) is None


def test_other_emails_do_not_count_toward_this_one(session):
    user = _user(session)
    _failures(session, rate_limit.EMAIL_MAX_FAILURES, email="someone@else.test")
    assert rate_limit.check_login_allowed(
        session, email=user.email, ip="10.0.0.1", user=user, now=NOW) is None


# --- indistinguishability -------------------------------------------------

def test_unknown_email_is_blocked_identically(session):
    """No User row exists, yet the block must look the same."""
    _failures(session, rate_limit.EMAIL_MAX_FAILURES, email="ghost@x.test")
    block = rate_limit.check_login_allowed(
        session, email="ghost@x.test", ip="10.0.0.1", user=None, now=NOW)
    assert block is not None
    assert block.reason == "email"


def test_unknown_and_real_email_produce_the_same_message(session):
    user = _user(session)
    _failures(session, rate_limit.EMAIL_MAX_FAILURES, email=user.email)
    _failures(session, rate_limit.EMAIL_MAX_FAILURES, email="ghost@x.test")
    real = rate_limit.check_login_allowed(
        session, email=user.email, ip="10.0.0.1", user=user, now=NOW)
    ghost = rate_limit.check_login_allowed(
        session, email="ghost@x.test", ip="10.0.0.1", user=None, now=NOW)
    assert real.message_key == ghost.message_key
    assert real.retry_after_minutes == ghost.retry_after_minutes


# --- the per-IP window ----------------------------------------------------

def test_ip_threshold_blocks_spray_across_many_accounts(session):
    """Few failures per address, many addresses — under the email limit
    every time, which is exactly the attack the IP limit exists to stop."""
    for i in range(rate_limit.IP_MAX_FAILURES):
        _failures(session, 1, email=f"user{i}@x.test", ip="10.0.0.9")
    block = rate_limit.check_login_allowed(
        session, email="fresh@x.test", ip="10.0.0.9", user=None, now=NOW)
    assert block is not None
    assert block.reason == "ip"


def test_ip_limit_ignores_other_ips(session):
    for i in range(rate_limit.IP_MAX_FAILURES):
        _failures(session, 1, email=f"user{i}@x.test", ip="10.0.0.9")
    assert rate_limit.check_login_allowed(
        session, email="fresh@x.test", ip="10.0.0.10", user=None, now=NOW) is None


def test_missing_ip_does_not_block_everyone(session):
    """request.client can be None; a null IP must not collapse every such
    attempt into one shared bucket."""
    for i in range(rate_limit.IP_MAX_FAILURES):
        _failures(session, 1, email=f"user{i}@x.test", ip=None)
    assert rate_limit.check_login_allowed(
        session, email="fresh@x.test", ip=None, user=None, now=NOW) is None


# --- escalation to a permanent lock ---------------------------------------

def test_first_lockout_counts_but_does_not_lock_permanently(session):
    # note_failed_attempt() runs *after* the attempt has been logged, so the
    # tripping failure is already among these.
    _failures(session, rate_limit.EMAIL_MAX_FAILURES)
    user = _user(session)
    assert rate_limit.note_failed_attempt(
        session, email=user.email, ip="10.0.0.1", user=user, now=NOW) is True
    session.refresh(user)
    assert user.failed_lockouts == 1
    assert user.locked_at is None


def test_second_lockout_locks_permanently(session):
    user = _user(session)
    for round_no in range(2):
        # Far enough apart that the first round's failures have aged out of
        # the window — otherwise this would be one long lockout, not two.
        at = NOW + rate_limit.EMAIL_WINDOW * 2 * round_no
        _failures(session, rate_limit.EMAIL_MAX_FAILURES, at=at)
        rate_limit.note_failed_attempt(
            session, email=user.email, ip="10.0.0.1", user=user, now=at)
    session.refresh(user)
    assert user.failed_lockouts == 2
    assert user.locked_at is not None


def test_permanent_lock_blocks_even_with_a_clean_window(session):
    user = _user(session)
    user.locked_at = NOW - timedelta(days=30)
    session.add(user)
    session.commit()
    block = rate_limit.check_login_allowed(
        session, email=user.email, ip="10.0.0.1", user=user, now=NOW)
    assert block is not None
    assert block.permanent is True
    assert block.retry_after_minutes is None


def test_failures_below_threshold_do_not_count_as_a_lockout(session):
    user = _user(session)
    rate_limit.note_failed_attempt(
        session, email=user.email, ip="10.0.0.1", user=user, now=NOW)
    session.refresh(user)
    assert user.failed_lockouts == 0


def test_unknown_email_escalation_persists_nothing(session):
    """There is no row to flag — this must not raise."""
    _failures(session, rate_limit.EMAIL_MAX_FAILURES - 1, email="ghost@x.test")
    rate_limit.note_failed_attempt(
        session, email="ghost@x.test", ip="10.0.0.1", user=None, now=NOW)


# --- clearing -------------------------------------------------------------

def test_successful_login_resets_the_lockout_count(session):
    user = _user(session)
    user.failed_lockouts = 1
    session.add(user)
    session.commit()
    rate_limit.note_successful_login(session, user)
    session.refresh(user)
    assert user.failed_lockouts == 0


def test_unlock_clears_the_permanent_lock(session):
    user = _user(session)
    user.locked_at = NOW
    user.failed_lockouts = 2
    session.add(user)
    session.commit()

    rate_limit.unlock(session, user, unlocked_by="admin@x.test")
    session.refresh(user)
    assert user.locked_at is None
    assert user.failed_lockouts == 0
    assert rate_limit.check_login_allowed(
        session, email=user.email, ip="10.0.0.1", user=user,
        now=NOW + rate_limit.EMAIL_WINDOW * 2) is None


def test_unlock_also_clears_the_temporary_window(session):
    """An unlock must let them in NOW, not in fifteen minutes.

    The permanent lock and the temporary window are separate mechanisms, so
    clearing only the first left the account still shut out by failures that
    are, by definition, the ones the admin just forgave. That defeats the
    reason a permanent lock is acceptable at all: recovery bounded by how
    fast an admin answers rather than by a timer.
    """
    user = _user(session)
    _failures(session, rate_limit.EMAIL_MAX_FAILURES, at=NOW)
    user.locked_at = NOW
    session.add(user)
    session.commit()

    rate_limit.unlock(session, user, unlocked_by="admin@x.test", now=NOW)

    # A moment later — still deep inside the 15-minute window.
    assert rate_limit.check_login_allowed(
        session, email=user.email, ip="10.0.0.1", user=user,
        now=NOW + timedelta(seconds=30)) is None


def test_unlock_does_not_forgive_failures_that_come_after_it(session):
    """The barrier is the unlock instant, not a blanket amnesty: an attacker
    who resumes after an unlock must trip the lockout again."""
    user = _user(session)
    _failures(session, rate_limit.EMAIL_MAX_FAILURES, at=NOW)
    user.locked_at = NOW
    session.add(user)
    session.commit()
    rate_limit.unlock(session, user, unlocked_by="admin@x.test", now=NOW)

    later = NOW + timedelta(minutes=1)
    _failures(session, rate_limit.EMAIL_MAX_FAILURES, at=later)
    assert rate_limit.check_login_allowed(
        session, email=user.email, ip="10.0.0.1", user=user,
        now=later + timedelta(seconds=1)) is not None


def test_unlock_does_not_clear_an_attacking_ip(session):
    """Unlocking one victim must not hand the source of the attack a fresh
    budget to spend on everybody else."""
    user = _user(session)
    for i in range(rate_limit.IP_MAX_FAILURES):
        _failures(session, 1, email=f"user{i}@x.test", ip="10.0.0.9", at=NOW)
    user.locked_at = NOW
    session.add(user)
    session.commit()

    rate_limit.unlock(session, user, unlocked_by="admin@x.test", now=NOW)

    block = rate_limit.check_login_allowed(
        session, email="other@x.test", ip="10.0.0.9", user=None,
        now=NOW + timedelta(seconds=30))
    assert block is not None and block.reason == "ip"


def test_one_typo_after_an_unlock_does_not_relock(session):
    """The barrier has to apply to the escalation counter too. Otherwise the
    first mistyped password after being let back in would re-trip the lockout
    on forgiven failures — and, with the streak already at one, escalate
    straight back to permanent."""
    user = _user(session)
    _failures(session, rate_limit.EMAIL_MAX_FAILURES, at=NOW)
    user.locked_at = NOW
    user.failed_lockouts = 1
    session.add(user)
    session.commit()
    rate_limit.unlock(session, user, unlocked_by="admin@x.test", now=NOW)

    later = NOW + timedelta(minutes=1)
    _failures(session, 1, at=later)
    assert rate_limit.note_failed_attempt(
        session, email=user.email, ip="10.0.0.1", user=user, now=later) is False
    session.refresh(user)
    assert user.locked_at is None


def test_unlock_is_recorded_for_the_audit_log(session):
    user = _user(session)
    user.locked_at = NOW
    session.add(user)
    session.commit()

    rate_limit.unlock(session, user, unlocked_by="admin@x.test")
    kinds = [e.kind for e in session.exec(select(AccessEvent))]
    assert rate_limit.KIND_UNLOCK in kinds


def test_locked_users_lists_only_locked_accounts(session):
    locked = _user(session, email="locked@x.test")
    _user(session, email="fine@x.test")
    locked.locked_at = NOW
    session.add(locked)
    session.commit()

    assert [u.email for u in rate_limit.locked_users(session)] == ["locked@x.test"]
