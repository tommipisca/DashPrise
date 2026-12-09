# DashPrise

Unified internal operations dashboard with role-based views (manager, staff, field worker, admin, HR).

DashPrise is a personal project exploring what an internal company tool looks like when it's *one* platform instead of a pile of separate, specialized ones (a print manager here, a time-tracking app there, a shared drive somewhere else). Everyone signs in to the same place; what they see depends on their role. The UI is bilingual (English/Italian) with light and dark themes.

## Vision

The long-term idea is a single dashboard covering most of what a small-to-mid-size company currently juggles across disconnected tools — self-hosted, so it runs on the company's own network instead of depending on third-party cloud services. Modules, roughly in the order they're built:

1. **Facility status monitoring** *(built)* — a live map of company sites with status (healthy / warning / active alarm / alarm being handled), updated over WebSocket, so managers get an at-a-glance view instead of digging through emails. Clicking a region zooms the map into it and plots each site at its real geographic position as a status-coloured dot, pulsing while an alarm is unattended; each site carries a registry (address, coordinates, plant type and capacity, client, on-site contact) shown on its detail page, which the manager maintains from a dedicated form — placing a site by clicking the map. Sites are decommissioned rather than deleted, so a finished contract keeps its history. A field worker can take an alarm in charge, describe it and resolve it; each site has a detail page with a full problem/attention episode log. Currently built with **simulated data**; in production it's designed to pull real status from the company's own systems (the simulated feed is a dev/portfolio stand-in, swappable at a single point). Either way, DashPrise is a visualization layer, not a certified monitoring/alarm system, and must never be relied on as one. See "A note on scope" below.
2. **Employee status & leave** *(built)* — availability computed from each person's work schedule (and their approved leave), plus a leave module: anyone can request time off, HR and admins review/approve them, a per-employee detail shows their schedule and leave at a glance, and month calendars show absences at three scopes: your own on "My leave", everybody's in HR's "Leave management", one person's on their employee detail.
3. **User administration** *(built)* — an admin role with a screen to create/edit/remove accounts and an access log, replacing the dev seed script.
4. **Lightweight file changelog** *(planned)* — a human-readable "who changed this file and why" history for shared documents, without requiring anyone to learn Git.
5. **Device/resource management** *(built)* — finding and using the right shared device through an orbitable 3D model of the office instead of a long, cryptic device list. The 3D view is an enhancement: the same information is a searchable, keyboard-navigable list that works with JavaScript off.
6. **HR complaints** *(planned)* — handling employee complaints/cases alongside leave.

This list is a roadmap, not a promise — modules will only get built if the ones before them turn out well.

## A note on scope

During development this project runs on **simulated data** for the facility status module — there's no real feed wired in yet. In production, though, DashPrise is meant to connect to the company's own systems/APIs and show **real** status; that's the whole point of a shared internal dashboard, and the code is structured so that the simulated feed can be swapped for a real one at a single place.

What stays fixed is a boundary of *responsibility*, not of data: DashPrise is a **visualization/aggregation layer**. It can mirror and display authoritative monitoring/alarm systems, but it must never be positioned as — or relied on as — the certified safety system itself. Knowing whether real equipment is overheating is the job of validated, properly tested systems owned by the people accountable for that safety; a dashboard like this sits alongside them, not in their place. The value here is in the architecture and the UI/UX.

## Tech stack

- Python 3 + [FastAPI](https://fastapi.tiangolo.com/)
- [SQLModel](https://sqlmodel.tiangolo.com/) (SQLAlchemy + Pydantic) with SQLite for local development
- Cookie-based sessions (Starlette's `SessionMiddleware`) for authentication — no self-registration; accounts are provisioned by an admin (a seed script for development; an admin screen in the app)
- Live facility updates over **WebSockets**; a background task simulates the status feed
- Server-rendered Jinja2 templates + plain CSS/JS, progressive-enhancement first (forms work without JS; JS enhances where it helps), the same approach used in [PaperSieve](https://github.com/tommipisca/PaperSieve)
- Lightweight in-house **internationalization** (EN/IT JSON catalogs, no external i18n library) and a semantic-token **light/dark theme** system, both WCAG-AA checked

## Local setup

```bash
# 1. Clone the repository
git clone https://github.com/tommipisca/DashPrise.git
cd DashPrise

# 2. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate      # on Windows: .venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Seed development data
python scripts/seed_users.py       # one test account per role
python scripts/seed_facilities.py  # simulated sites across regions
python scripts/seed_office.py      # the office layout + its shared devices
python scripts/seed_leave.py       # a few sample leave requests (optional)

# 5. Run the app locally
uvicorn app.main:app --reload
```

The app will be available at `http://127.0.0.1:8000`. Log in with one of the accounts printed by the seed script — password is `{role}123`:

| Role | Email | Sees |
|------|-------|------|
| Manager | `manager@dashprise.test` | Sites map, employee status, site detail |
| Field worker | `field@dashprise.test` | Their alarms/attention, take-in-charge & resolve |
| Admin | `admin@dashprise.test` | User management, access log, leave review, employee status |
| HR | `hr@dashprise.test` | Leave management, employee status |
| Staff | `staff@dashprise.test` | (office modules are on the roadmap) |

Everyone also has a **"My leave"** page. On first run a SQLite database is created at `dashprise.db` (excluded from git). Catalogs are loaded once at import, so a `.json` translation edit needs a server restart (`--reload` watches `*.py` only; use `--reload-include "*.json"` to hot-reload them).

## Run with Docker

The same development setup in one command, with no virtual environment to manage (needs [Docker](https://docs.docker.com/get-docker/) with Compose):

```bash
docker compose up --build        # seed the dev data and start on http://localhost:8000
docker compose run --rm tests    # run the test suite
docker compose down -v           # stop, and delete the dev database
```

The seed scripts run on every start and skip whatever already exists, so the accounts above work right away. The code under `app/` and `scripts/` is mounted into the container: edits (translation catalogs included) reload the server without a rebuild; rebuild with `--build` only after changing the requirements. The database lives in a Docker volume, separate from a local `dashprise.db`.

For a deployment, `docker build -t dashprise .` produces a production image (`DASHPRISE_ENV=production`, no reload, no seed data). It refuses to start without a private `SECRET_KEY`, and the database should go on a volume mounted at `/data`:

```bash
docker run -d -p 8000:8000 -e SECRET_KEY=<a long random value> -v dashprise-data:/data dashprise
```

The production image seeds nothing, but `scripts/` is included so they can be run with `docker exec <container> python scripts/...`. Keep in mind that `seed_users.py` creates the development accounts with their well-known passwords: fine for a trial run, not for a real instance.

## Project structure

```
DashPrise/
├── app/
│   ├── main.py            # FastAPI app, middleware, routing, lifespan
│   ├── database.py        # SQLModel engine/session + tiny SQLite column migrations
│   ├── models.py          # User (+ Role enum, work schedule), Facility (+ registry),
│   │                      #   Problem, LeaveRequest, AccessEvent
│   ├── auth.py            # password hashing, session helpers, require_role(...)
│   ├── simulation.py      # background task: simulated facility-status feed
│   ├── ws.py              # WebSocket broadcast helpers
│   ├── availability.py    # employee availability (schedule + approved leave)
│   ├── problems.py        # site problem/attention episode lifecycle
│   ├── geo.py             # lat/lon <-> map coordinates + region geometry
│   ├── site_registry.py   # site form validation (pure)
│   ├── leave.py           # leave-request validation + review rules
│   ├── calendar_view.py   # leave calendar: month grid + entry shaping (pure)
│   ├── leave_calendar.py  # DB glue for the calendars (scope per page)
│   ├── i18n.py / templating.py  # in-house EN/IT i18n
│   ├── routers/           # auth, dashboard, facilities, sites_admin, leave, admin,
│   │                      #   devices, language, theme
│   ├── templates/         # Jinja2 templates
│   └── static/            # style.css (design tokens) + app.js
├── scripts/               # dev-only seeders (users, facilities, leave, resets)
├── tests/                 # pytest unit tests (215, no browser or network needed)
├── requirements.txt / requirements-dev.txt
└── README.md
```

## Roadmap

- [x] Facility status map (simulated data), live updates via WebSocket
- [x] Site detail with problem/attention episode log; field-worker take-in-charge & resolve
- [x] Site registry (address, coordinates, plant data, client, contact) + geographic map: click a region to zoom in and see each site plotted at its real position
- [x] Admin role + screen for managing user accounts (replacing the seed script) + access log
- [x] Internationalization (EN/IT) and light/dark themes
- [x] Employee availability view (schedule-based) + per-employee detail
- [x] HR role
- [x] Leave (ferie) module — requests for everyone, HR/admin review, availability integration
- [x] Leave calendars — personal (My leave), all-employees (Leave management), per-employee (Employee status)
- [x] Manager-owned site registry — create/edit sites, place them by clicking the map, decommission and reinstate
- [ ] More usable site list (search, status filters, sorting)
- [ ] Deeper episode history (unified timeline, time-to-resolve)
- [ ] HR complaints module *(deferred indefinitely)*
- [ ] Lightweight per-file changelog *(deferred indefinitely)*
- [x] Devices module — a 3D model of the office with every shared device placed in it (printers, plotters, scanners, displays, projectors, network gear), how to connect to each, live status and consumables, role-based access, and fault reporting handled by admins

## License

Distributed under the [MIT license](LICENSE).
