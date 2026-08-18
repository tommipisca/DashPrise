"""Dashboard routes.

The manager's `/dashboard` is now a landing page: a hero plus a grid of
navigation cards (one per section), rather than the facility map itself. The
sites map + list moved to its own page, `/dashboard/sites`, so the landing
page stays light (no map, no WebSocket) until you actually open Sites.

Staff and field-worker `/dashboard` views are unchanged: staff still get a
placeholder, field workers still get their alarms-only list — see
templates/dashboard.html and static/app.js.
"""

from fastapi import APIRouter, Depends, Request

from ..auth import require_role, require_user
from ..models import Role, User
from ..templating import templates

router = APIRouter()

# The manager landing page's navigation cards. `available` cards link to a
# built section; the rest render as greyed-out "coming soon" placeholders
# that advertise the roadmap (see README). Titles/descriptions are looked up
# by id in the catalogs (home.card.<id>.title / .desc). Adding a module here
# is all it takes to surface it on the home page.
MANAGER_SECTIONS = [
    {"id": "sites", "href": "/dashboard/sites", "available": True},
    {"id": "employees", "href": None, "available": False},
    {"id": "changelog", "href": None, "available": False},
    {"id": "devices", "href": None, "available": False},
]

# The admin landing cards. Admin is administration-only (see models.Role):
# only "users" is built; settings/logs are roadmap placeholders.
ADMIN_SECTIONS = [
    {"id": "users", "href": "/admin/users", "available": True},
    {"id": "settings", "href": None, "available": False},
    {"id": "logs", "href": "/admin/logs", "available": True},
]

# Which landing cards each role's /dashboard shows. Roles not listed here get
# a non-card view instead (staff a placeholder, field workers their alarm
# list) — see dashboard.html.
_SECTIONS_BY_ROLE = {
    Role.MANAGER: MANAGER_SECTIONS,
    Role.ADMIN: ADMIN_SECTIONS,
}


@router.get("/dashboard")
def dashboard(request: Request, user: User = Depends(require_user)):
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {"user": user, "sections": _SECTIONS_BY_ROLE.get(user.role)},
    )


@router.get("/dashboard/sites")
def sites(request: Request, user: User = Depends(require_role(Role.MANAGER))):
    # The facility map + list, split out of the landing page. Manager-only
    # for now (field workers have their own alarms-only view on /dashboard);
    # the other roles get the standard 403 from require_role.
    return templates.TemplateResponse(request, "sites.html", {"user": user})
