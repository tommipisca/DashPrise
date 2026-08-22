"""Every route must declare who is allowed to reach it.

This test guards against the one authorization mistake that is silent: adding
a route and forgetting its `Depends(require_user)` / `Depends(require_role(...))`.
Nothing about a missing dependency looks wrong — the page renders, the tests
for its own behaviour pass, and it is simply readable by anyone who knows the
URL. There is no runtime symptom to notice.

Rather than trusting a reviewer to spot it, this walks every route FastAPI has
registered and requires each one either to depend on require_user (which
require_role also does, via its inner closure — so both are covered by looking
for the one function) or to be listed below as deliberately public.

Adding a genuinely public route means adding it to PUBLIC_PATHS with a reason.
That is the point: it makes "this is reachable by anyone" a decision someone
wrote down, instead of an omission.
"""

from fastapi.routing import APIRoute, APIWebSocketRoute

from app.auth import require_user
from app.main import app

# Paths reachable without being logged in, each for a stated reason.
PUBLIC_PATHS = {
    # The login page and its form post — the way in; can't require a session.
    "/login",
    # Clears the session. Harmless without one, and requiring auth to log out
    # would strand anyone holding a session the server no longer accepts.
    "/logout",
    # Redirects to /dashboard, which does the actual access check.
    "/",
    # Cookie-setting preference toggles, usable from the login page itself
    # (you may need to switch language *before* you can read the form). They
    # write nothing but a cookie, and their `next` parameter is already
    # guarded against open redirects — see _safe_next in each router.
    "/language",
    "/theme",
}

# WebSocket routes authenticate by hand from websocket.session, because a
# dependency cannot reject a handshake the way an HTTP dependency can reject a
# request — see the close(code=1008) calls in the two routers. They are
# verified by their own integration tests (test_devices.py and the facility
# WebSocket tests), not by dependency inspection.
MANUALLY_AUTHENTICATED_WEBSOCKETS = {
    "/ws/facilities",
    "/ws/devices",
}

# FastAPI's own generated routes. /docs, /redoc and /openapi.json publish the
# whole route map, which is why main.py switches them off in production — see
# test_production_config.py.
FRAMEWORK_PATHS = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}


def _depends_on_require_user(route) -> bool:
    """Whether require_user appears anywhere in the route's dependency tree.

    Walking the whole tree rather than the top level matters: require_role()
    returns a closure that itself depends on require_user, so a route guarded
    by require_role has it one level down, not at the surface.
    """
    seen = []
    stack = list(route.dependant.dependencies)
    while stack:
        dependant = stack.pop()
        seen.append(dependant.call)
        stack.extend(dependant.dependencies)
    return require_user in seen


def _protected_routes():
    for route in app.routes:
        if not isinstance(route, (APIRoute, APIWebSocketRoute)):
            continue  # Mount (/static), plain Starlette routes
        if route.path in FRAMEWORK_PATHS:
            continue
        yield route


def test_every_route_is_either_protected_or_declared_public():
    unprotected = [
        f"{sorted(getattr(route, 'methods', ['WS']))} {route.path}"
        for route in _protected_routes()
        if route.path not in PUBLIC_PATHS
        and route.path not in MANUALLY_AUTHENTICATED_WEBSOCKETS
        and not _depends_on_require_user(route)
    ]
    assert not unprotected, (
        "These routes require no authentication and are not declared public "
        "in tests/test_route_authorization.py:\n  "
        + "\n  ".join(unprotected)
        + "\n\nAdd Depends(require_user) or Depends(require_role(...)) to the "
          "route, or add its path to PUBLIC_PATHS with a reason."
    )


def test_the_public_list_has_not_gone_stale():
    """A path listed as public that no longer exists is a stale exemption —
    and the next route to reuse that path would inherit it silently."""
    live = {route.path for route in _protected_routes()}
    stale = (PUBLIC_PATHS | MANUALLY_AUTHENTICATED_WEBSOCKETS) - live
    assert not stale, f"Declared public but no longer routed: {sorted(stale)}"


def test_admin_routes_require_the_admin_role():
    """Sharper than the blanket check: /admin/* must not be merely
    logged-in-only. Being signed in as a field worker is not admin access."""
    from app.models import Role

    for route in _protected_routes():
        if not route.path.startswith("/admin"):
            continue
        allowed = set()
        stack = list(route.dependant.dependencies)
        while stack:
            dependant = stack.pop()
            # require_role's closure carries the roles it was built with.
            closure = getattr(dependant.call, "__closure__", None) or ()
            for cell in closure:
                if isinstance(cell.cell_contents, tuple):
                    allowed.update(
                        c for c in cell.cell_contents if isinstance(c, Role))
            stack.extend(dependant.dependencies)
        assert allowed == {Role.ADMIN}, (
            f"{route.path} should be admin-only, resolved roles: {allowed or 'none'}"
        )
