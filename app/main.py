"""Application entry point for DashPrise.

Run locally with:
    uvicorn app.main:app --reload
"""

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session
from starlette.middleware.sessions import SessionMiddleware

from . import config
from .auth import NotAuthenticatedException
from .database import engine, init_db
from .device_simulation import run_device_simulation_loop
from .problems import backfill_open_problems
from .routers import admin as admin_router
from .routers import admin_devices as admin_devices_router
from .routers import auth as auth_router
from .routers import dashboard as dashboard_router
from .routers import devices as devices_router
from .routers import facilities as facilities_router
from .routers import language as language_router
from .routers import leave as leave_router
from .routers import sites_admin as sites_admin_router
from .routers import theme as theme_router
from .simulation import run_simulation_loop

logger = logging.getLogger("dashprise")

# The session cookie is signed with this key; anyone who knows it can forge a
# logged-in session for any user. With DASHPRISE_ENV=production, resolving it
# RAISES rather than falling back — see app/config.py for why a crash at boot
# beats a warning in a log. Outside production the built-in development key
# still applies, so the README's one-command local run needs no setup, and the
# warning below stays as the reminder.
SECRET_KEY = config.resolve_secret_key()
if SECRET_KEY == config.DEV_SECRET_KEY:
    logger.warning(
        "SECRET_KEY is not set — falling back to the insecure built-in "
        "development key. Set the SECRET_KEY environment variable before "
        "deploying: with the default key, session cookies can be forged."
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # Ensure any facility already in an alarm state has an open Problem, so
    # existing alarms show up in the site detail log right away.
    with Session(engine) as session:
        backfill_open_problems(session)
    # Runs for the lifetime of the process, randomly nudging facility
    # statuses so the dashboard has something live to show — see
    # app/simulation.py. Cancelled on shutdown rather than left to be
    # killed abruptly with the process, so its `finally`/cleanup (none
    # yet, but the pattern's here if that changes) would still run.
    simulation_task = asyncio.create_task(run_simulation_loop())
    # The devices module has its own simulator, deliberately separate from the
    # facility one: the two stand in for different future data sources (SNMP
    # polling of the office equipment vs the company's site-status API), so
    # they get separate loops and separate swap points.
    device_task = asyncio.create_task(run_device_simulation_loop())
    yield
    # Cancel the loop and then await it, so it actually unwinds (running
    # any cleanup in its finally blocks) before shutdown completes,
    # rather than being abandoned mid-tick. Awaiting a cancelled task
    # re-raises CancelledError, which we swallow — that's the expected,
    # successful outcome here, not an error.
    for task in (simulation_task, device_task):
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


# docs_kwargs() withholds /docs, /redoc and /openapi.json in production, where
# publishing the full route map serves nobody but an attacker.
app = FastAPI(title="DashPrise", lifespan=lifespan, **config.docs_kwargs())

# Signs the session cookie so the browser can't tamper with it. The key is
# resolved and validated above. The rest comes from config.session_cookie_kwargs():
# same_site="lax" means the cookie is not sent on cross-site POST requests,
# which is what protects the acknowledge and logout actions from CSRF without
# needing a separate anti-CSRF token; https_only marks it Secure in production
# only (a Secure cookie is never sent over the plain HTTP used locally); and
# max_age caps how long a session can live at all. The complementary idle
# timeout lives in auth.get_current_user, since a cookie cannot express
# "expires after inactivity" by itself.
app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    **config.session_cookie_kwargs(),
)

app.mount("/static", StaticFiles(directory="app/static"), name="static")

app.include_router(auth_router.router)
# BEFORE the dashboard router, deliberately: dashboard owns
# /dashboard/sites/{facility_id} with an int parameter, and FastAPI matches in
# registration order without falling through on a type mismatch — the other
# way round, /dashboard/sites/manage would be answered with a 422. There is a
# test asserting that page returns 200, so this can't be quietly reordered.
app.include_router(sites_admin_router.router)
app.include_router(dashboard_router.router)
app.include_router(facilities_router.router)
app.include_router(devices_router.router)
app.include_router(leave_router.router)
app.include_router(language_router.router)
app.include_router(theme_router.router)
app.include_router(admin_router.router)
app.include_router(admin_devices_router.router)


@app.exception_handler(NotAuthenticatedException)
async def not_authenticated_handler(request: Request, exc: NotAuthenticatedException):
    return RedirectResponse(url="/login", status_code=303)


@app.get("/")
def root():
    return RedirectResponse(url="/dashboard", status_code=303)
