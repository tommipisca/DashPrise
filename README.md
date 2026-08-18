# DashPrise

Unified internal operations dashboard with role-based views (manager/staff/field worker).

DashPrise is a personal project exploring what an internal company tool looks like when it's *one* platform instead of a pile of separate, specialized ones (a print manager here, a time-tracking app there, a shared drive somewhere else). Everyone signs in to the same place; what they see depends on their role.

## Vision

The long-term idea is a single dashboard covering most of what a small-to-mid-size company currently juggles across disconnected tools — self-hosted, so it runs on the company's own network instead of depending on third-party cloud services. Planned/considered modules, roughly in the order they're likely to get built:

1. **Facility status monitoring** (first module) — a map of company sites/facilities with live status (healthy / warning / active issue / issue being handled), so managers get an at-a-glance view instead of digging through emails. Currently built with **simulated data**; in production it's designed to pull real status from the company's own systems (the simulated feed is a dev/portfolio stand-in for that, swappable at a single point). Either way, DashPrise is a visualization layer, not a certified monitoring/alarm system, and must never be relied on as one. See "A note on scope" below.
2. **Staff/team availability** — who's on leave, who's reachable, filterable by role.
3. **Lightweight file changelog** — a human-readable "who changed this file and why" history for shared documents, without requiring anyone to learn Git.
4. **Device/resource management** — e.g. finding and using the right shared printer via a floor map instead of a long device list.

This list is a roadmap, not a promise — modules will only get built if the ones before them turn out well.

## A note on scope

During development this project runs on **simulated data** for the facility status module — there's no real feed wired in yet. In production, though, DashPrise is meant to connect to the company's own systems/APIs and show **real** status; that's the whole point of a shared internal dashboard, and the code is structured so that the simulated feed can be swapped for a real one at a single place.

What stays fixed is a boundary of *responsibility*, not of data: DashPrise is a **visualization/aggregation layer**. It can mirror and display authoritative monitoring/alarm systems, but it must never be positioned as — or relied on as — the certified safety system itself. Knowing whether real equipment is overheating is the job of validated, properly tested systems owned by the people accountable for that safety; a dashboard like this sits alongside them, not in their place. The value here is in the architecture and the UI/UX.

## Tech stack

- Python 3 + [FastAPI](https://fastapi.tiangolo.com/)
- [SQLModel](https://sqlmodel.tiangolo.com/) (SQLAlchemy + Pydantic) with SQLite for local development
- Cookie-based sessions (Starlette's `SessionMiddleware`) for authentication — no self-registration; accounts are provisioned by an admin (currently: a seed script, see below)
- Server-rendered Jinja2 templates + plain CSS/JS, the same progressive-enhancement approach used in [PaperSieve](https://github.com/tommipisca/PaperSieve) — a real-time module (WebSockets) will be the first place this app reaches for more JS than that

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

# 4. Create test accounts (one per role)
python scripts/seed_users.py

# 5. Run the app locally
uvicorn app.main:app --reload
```

The app will be available at `http://127.0.0.1:8000`. Log in with one of the accounts printed by the seed script (e.g. `manager@dashprise.test` / `manager123`).

On first run, a SQLite database is automatically created at `dashprise.db` (excluded from git).

## Project structure

```
DashPrise/
├── app/
│   ├── main.py            # FastAPI app instance, middleware, routing
│   ├── database.py        # SQLModel engine/session setup
│   ├── models.py          # User model + Role enum
│   ├── auth.py             # password hashing, session helpers, role-based access
│   ├── routers/
│   │   ├── auth.py         # /login, /logout
│   │   └── dashboard.py    # /dashboard
│   ├── templates/          # Jinja2 templates
│   └── static/             # CSS + JS
├── scripts/
│   └── seed_users.py       # dev-only: creates one test account per role
├── requirements.txt
└── README.md
```

## Roadmap

- [ ] Facility status map (simulated data), live updates via WebSocket
- [ ] Staff/team availability view
- [ ] Lightweight per-file changelog
- [ ] Device/resource management (starting with shared printers)
- [x] Admin role + screen for managing user accounts (replacing the seed script)

## License

Distributed under the [MIT license](LICENSE).
