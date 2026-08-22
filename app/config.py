"""Deployment-environment configuration.

One question — "are we in production?" — decides several things that must not
be decided independently, because getting any one of them wrong on a public
instance is a security bug:

  * whether a missing SECRET_KEY is a warning or a refusal to start,
  * whether the session cookie is marked Secure,
  * whether the auto-generated API docs are published.

Set DASHPRISE_ENV=production on any instance reachable by anyone but you.
Everything defaults to development, so a local `uvicorn app.main:app --reload`
keeps working with no environment set up at all — including over plain HTTP,
which a Secure cookie would quietly break.

The functions here are deliberately pure and read the environment at CALL
time, not at import: that is what lets the tests exercise both environments in
one process without reimporting the application.
"""

import os
from datetime import timedelta

ENV_VAR = "DASHPRISE_ENV"
PRODUCTION = "production"

# The fallback key that makes the README's one-command local run work. Anyone
# who knows it can forge a session cookie for any user, including an admin —
# which is exactly why production refuses to start with it. It is a constant
# rather than a literal so main.py and the tests agree on what "the insecure
# one" means.
DEV_SECRET_KEY = "dev-secret-key-change-me"

# How long a session cookie survives at all, and how long it survives without
# activity. Before this, the cookie lasted 14 days with no idle limit, so a
# laptop left signed in — or lost — stayed signed in for a fortnight.
#
# Tuned for a work tool: sign in about once a day, and a machine abandoned for
# a full shift needs the password again. Both are cheap to change if the
# rhythm turns out to be wrong in practice.
SESSION_MAX_AGE = timedelta(hours=12)
SESSION_IDLE_TIMEOUT = timedelta(hours=8)

# Session key holding the last-activity timestamp (a POSIX float, so the
# cookie stays small and needs no date parsing on the way back in).
LAST_SEEN_KEY = "last_seen"


class InsecureConfiguration(RuntimeError):
    """Raised when production is configured in a way that can't be safe."""


def environment() -> str:
    return os.environ.get(ENV_VAR, "development").strip().lower()


def is_production() -> bool:
    return environment() == PRODUCTION


def resolve_secret_key() -> str:
    """The session-signing key, refusing to hand back the dev key in production.

    Failing at startup is deliberate and is the whole point of this function.
    The alternative — logging a warning and carrying on, which is what this
    replaced — produces an instance that looks completely healthy while every
    session cookie on it is forgeable by anyone who has read the repository.
    A crash at boot is noticed; a warning in a log nobody reads is not.
    """
    key = os.environ.get("SECRET_KEY") or ""
    if is_production() and (not key or key == DEV_SECRET_KEY):
        raise InsecureConfiguration(
            "SECRET_KEY must be set to a private value when "
            f"{ENV_VAR}={PRODUCTION}. Session cookies are signed with it, so "
            "the built-in development key would let anyone forge a session "
            "for any account, including an admin. Generate one with:\n"
            "    python -c \"import secrets; print(secrets.token_urlsafe(64))\""
        )
    return key or DEV_SECRET_KEY


def session_cookie_kwargs() -> dict:
    """Keyword arguments for Starlette's SessionMiddleware.

    `https_only` is conditional rather than always on because a Secure cookie
    is simply not sent over plain HTTP: switching it on unconditionally would
    make local development fail in the most confusing way available — login
    appears to succeed, then every page bounces back to the login form.
    """
    return {
        "same_site": "lax",
        "https_only": is_production(),
        "max_age": int(SESSION_MAX_AGE.total_seconds()),
    }


def docs_kwargs() -> dict:
    """FastAPI constructor arguments controlling the generated API docs.

    /docs, /redoc and /openapi.json publish every route, its parameters and
    its shape. That is useful locally and is a free map of the attack surface
    on a public instance, so production gets none of them.
    """
    if is_production():
        return {"docs_url": None, "redoc_url": None, "openapi_url": None}
    return {}
