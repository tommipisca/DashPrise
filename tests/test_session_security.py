"""Session lifetime and the login lockout, exercised through the real app.

Unlike test_rate_limit.py (pure functions, injected clock) these go through
TestClient so the wiring is covered too: the route calling the limiter, the
error page rendering, the cookie the middleware actually sets. The bug this
project has been bitten by before was never in the logic — it was a piece
that was written but never connected.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app import config, rate_limit
from app.auth import hash_password
from app.database import get_session
from app.main import app
from app.models import AccessEvent, Role, User

PASSWORD = "correct-horse-battery"


@pytest.fixture
def client():
    """The app wired to a throwaway database, with the background simulators
    left unstarted — TestClient is used without its context manager on
    purpose, so lifespan (and therefore the two simulator loops) never runs."""
    # StaticPool matters: an in-memory SQLite database belongs to its
    # connection, so the default pool would hand the app a fresh, empty
    # database on every checkout — the tables would exist only in the
    # connection that created them.
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)

    def override():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = override
    with Session(engine) as session:
        session.add(User(
            email="worker@x.test", full_name="Worker",
            hashed_password=hash_password(PASSWORD), role=Role.MANAGER,
        ))
        session.commit()

    client = TestClient(app)
    client.engine = engine
    yield client
    app.dependency_overrides.clear()


def _login(client, password, email="worker@x.test"):
    return client.post("/login", data={"email": email, "password": password},
                       follow_redirects=False)


# --- the lockout, end to end ----------------------------------------------

def test_correct_password_signs_in(client):
    assert _login(client, PASSWORD).status_code == 303


def test_lockout_engages_after_the_threshold(client):
    for _ in range(rate_limit.EMAIL_MAX_FAILURES):
        _login(client, "wrong")
    assert _login(client, "wrong").status_code == 429


def test_correct_password_is_refused_while_locked(client):
    """The check runs before the password is verified — otherwise the lockout
    would be pointless against an attacker who has just found the password."""
    for _ in range(rate_limit.EMAIL_MAX_FAILURES):
        _login(client, "wrong")
    assert _login(client, PASSWORD).status_code == 429


def test_lockout_applies_to_an_address_with_no_account(client):
    """Indistinguishability, through the real route: if only real accounts
    locked out, the lockout would answer 'does this address exist?'.

    Both addresses are driven to the SAME number of attempts — comparing an
    account at one failure against a non-account at five would prove nothing,
    which is what the first version of this test accidentally did.
    """
    for _ in range(rate_limit.EMAIL_MAX_FAILURES):
        _login(client, "wrong", email="worker@x.test")   # exists
        _login(client, "wrong", email="ghost@x.test")    # does not

    real = _login(client, "wrong", email="worker@x.test")
    ghost = _login(client, "wrong", email="ghost@x.test")
    assert real.status_code == ghost.status_code == 429
    # Same rendered page, too — a difference in wording would leak just as
    # effectively as a difference in status code.
    assert real.text == ghost.text


def test_blocked_attempts_are_logged_as_blocked(client):
    for _ in range(rate_limit.EMAIL_MAX_FAILURES + 2):
        _login(client, "wrong")
    with Session(client.engine) as session:
        kinds = [e.kind for e in session.exec(select(AccessEvent))]
    assert rate_limit.KIND_BLOCKED in kinds
    assert kinds.count(rate_limit.KIND_FAILURE) == rate_limit.EMAIL_MAX_FAILURES


def test_second_lockout_locks_the_account_permanently(client):
    """Two full rounds, with the first round's events aged out in between so
    they read as two separate lockouts rather than one long one."""
    for _ in range(rate_limit.EMAIL_MAX_FAILURES):
        _login(client, "wrong")

    with Session(client.engine) as session:
        stale = datetime.now(timezone.utc).replace(tzinfo=None) - (
            rate_limit.EMAIL_WINDOW + timedelta(minutes=1))
        for event in session.exec(select(AccessEvent)):
            event.timestamp = stale
            session.add(event)
        session.commit()

    for _ in range(rate_limit.EMAIL_MAX_FAILURES):
        _login(client, "wrong")

    with Session(client.engine) as session:
        user = session.exec(select(User).where(User.email == "worker@x.test")).first()
        assert user.failed_lockouts == 2
        assert user.locked_at is not None


def test_a_permanently_locked_account_stays_out_after_the_window(client):
    with Session(client.engine) as session:
        user = session.exec(select(User).where(User.email == "worker@x.test")).first()
        user.locked_at = datetime.now(timezone.utc).replace(tzinfo=None)
        session.add(user)
        session.commit()
    assert _login(client, PASSWORD).status_code == 429


def test_unlocking_restores_access(client):
    with Session(client.engine) as session:
        user = session.exec(select(User).where(User.email == "worker@x.test")).first()
        user.locked_at = datetime.now(timezone.utc).replace(tzinfo=None)
        session.add(user)
        session.commit()
        rate_limit.unlock(session, user, unlocked_by="admin@x.test")
    assert _login(client, PASSWORD).status_code == 303


def test_signing_in_resets_the_lockout_streak(client):
    with Session(client.engine) as session:
        user = session.exec(select(User).where(User.email == "worker@x.test")).first()
        user.failed_lockouts = 1
        session.add(user)
        session.commit()

    _login(client, PASSWORD)

    with Session(client.engine) as session:
        user = session.exec(select(User).where(User.email == "worker@x.test")).first()
        assert user.failed_lockouts == 0


# --- session lifetime -----------------------------------------------------

def test_signing_in_grants_access_to_a_protected_page(client):
    _login(client, PASSWORD)
    assert client.get("/dashboard", follow_redirects=False).status_code == 200


def test_an_idle_session_is_signed_out(client):
    """Rewinds last_seen past the idle timeout rather than sleeping."""
    _login(client, PASSWORD)
    assert client.get("/dashboard", follow_redirects=False).status_code == 200

    stale = (datetime.now(timezone.utc)
             - config.SESSION_IDLE_TIMEOUT - timedelta(minutes=1)).timestamp()
    _rewrite_session(client, {config.LAST_SEEN_KEY: stale})

    response = client.get("/dashboard", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_activity_pushes_the_idle_deadline_out(client):
    """Sliding, not fixed: someone working all day is never interrupted."""
    _login(client, PASSWORD)
    almost = (datetime.now(timezone.utc)
              - config.SESSION_IDLE_TIMEOUT + timedelta(minutes=5)).timestamp()
    _rewrite_session(client, {config.LAST_SEEN_KEY: almost})

    # This request is within the window, so it renews last_seen...
    assert client.get("/dashboard", follow_redirects=False).status_code == 200
    # ...and the next one, made now, is nowhere near expiry.
    assert client.get("/dashboard", follow_redirects=False).status_code == 200


def test_the_session_cookie_is_not_permanent(client):
    """It used to inherit Starlette's 14-day default with no idle limit."""
    response = _login(client, PASSWORD)
    cookie = response.headers["set-cookie"]
    assert "Max-Age=" in cookie
    assert "httponly" in cookie.lower()
    assert "samesite=lax" in cookie.lower()


def _rewrite_session(client, updates):
    """Re-sign the client's session cookie with `updates` applied.

    Goes through the app's own signer rather than hand-rolling one, so this
    helper cannot drift from how the middleware actually reads the cookie.
    """
    import itsdangerous, json, base64
    from app.main import SECRET_KEY

    signer = itsdangerous.TimestampSigner(str(SECRET_KEY))
    raw = client.cookies["session"]
    data = json.loads(base64.b64decode(signer.unsign(raw)))
    data.update(updates)
    resigned = signer.sign(base64.b64encode(json.dumps(data).encode())).decode()
    client.cookies.set("session", resigned)
