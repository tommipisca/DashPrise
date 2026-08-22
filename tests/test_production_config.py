"""Production-mode configuration guards (app/config.py).

These test the pure resolvers rather than a booted application, which is what
lets both environments be exercised in one process. main.py does nothing with
the results except pass them to FastAPI and SessionMiddleware, and
test_session_security.py covers that wiring end to end.
"""

import pytest

from app import config


@pytest.fixture
def production(monkeypatch):
    monkeypatch.setenv(config.ENV_VAR, config.PRODUCTION)


@pytest.fixture
def development(monkeypatch):
    monkeypatch.delenv(config.ENV_VAR, raising=False)


# --- environment detection ------------------------------------------------

def test_defaults_to_development(development):
    assert config.is_production() is False


def test_production_is_detected(production):
    assert config.is_production() is True


def test_environment_is_case_and_space_insensitive(monkeypatch):
    monkeypatch.setenv(config.ENV_VAR, "  Production ")
    assert config.is_production() is True


def test_an_unrecognised_value_is_not_production(monkeypatch):
    """Fail toward development: an unknown value must never silently disable
    the docs and set Secure cookies on an HTTP instance."""
    monkeypatch.setenv(config.ENV_VAR, "prod")
    assert config.is_production() is False


# --- SECRET_KEY -----------------------------------------------------------

def test_production_refuses_a_missing_secret_key(production, monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(config.InsecureConfiguration):
        config.resolve_secret_key()


def test_production_refuses_the_development_secret_key(production, monkeypatch):
    """Copying the fallback out of the repo into the environment must not
    satisfy the check — it is public, which is the whole problem."""
    monkeypatch.setenv("SECRET_KEY", config.DEV_SECRET_KEY)
    with pytest.raises(config.InsecureConfiguration):
        config.resolve_secret_key()


def test_production_accepts_a_real_secret_key(production, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "a-genuinely-private-value")
    assert config.resolve_secret_key() == "a-genuinely-private-value"


def test_development_falls_back_without_raising(development, monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    assert config.resolve_secret_key() == config.DEV_SECRET_KEY


# --- session cookie -------------------------------------------------------

def test_cookie_is_secure_in_production(production):
    assert config.session_cookie_kwargs()["https_only"] is True


def test_cookie_is_not_secure_in_development(development):
    """A Secure cookie is not sent over plain HTTP, so switching this on
    locally would break login in a maximally confusing way."""
    assert config.session_cookie_kwargs()["https_only"] is False


def test_cookie_keeps_lax_same_site_in_both(production):
    assert config.session_cookie_kwargs()["same_site"] == "lax"


def test_cookie_lifetime_is_capped(development):
    max_age = config.session_cookie_kwargs()["max_age"]
    assert max_age == int(config.SESSION_MAX_AGE.total_seconds())
    # The point of the change: it used to be Starlette's 14-day default.
    assert max_age < 14 * 24 * 3600


# --- API docs -------------------------------------------------------------

def test_docs_are_withheld_in_production(production):
    kwargs = config.docs_kwargs()
    assert kwargs == {"docs_url": None, "redoc_url": None, "openapi_url": None}


def test_docs_are_available_in_development(development):
    assert config.docs_kwargs() == {}
