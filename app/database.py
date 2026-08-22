"""Database engine and session setup.

DashPrise uses SQLModel (a thin layer that combines SQLAlchemy's ORM with
Pydantic's data validation) instead of plain SQLAlchemy — it pairs
naturally with FastAPI's own type-hint-driven style, since the same model
class doubles as both the database table definition and a validated data
shape you can use directly in request/response types later.
"""

import os

from sqlmodel import Session, SQLModel, create_engine

# SQLite for local development, same as PaperSieve. A real deployment
# (see README roadmap) would point DATABASE_URL at a proper server
# database instead, without any other code changes.
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./dashprise.db")

# SQLite only allows a connection to be used from the thread that created
# it by default, which conflicts with how FastAPI/Starlette may hand
# requests to different worker threads. This relaxes that restriction;
# it's a no-op (and harmless) for non-SQLite databases.
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(DATABASE_URL, connect_args=connect_args)


# Columns added to existing tables after they were first created. `create_all`
# only creates missing *tables*, not missing *columns*, so a dev database made
# before a field was added would otherwise raise "no such column". This is a
# deliberately tiny, SQLite-only, idempotent stand-in for a migration tool — a
# real deployment would use Alembic. Defaults mirror the models so existing
# rows get sensible values.
_SQLITE_COLUMN_MIGRATIONS = {
    "user": {
        "work_days": "TEXT NOT NULL DEFAULT '0,1,2,3,4'",
        "work_start": "TEXT NOT NULL DEFAULT '09:00:00'",
        "work_end": "TEXT NOT NULL DEFAULT '17:00:00'",
    },
    "problem": {
        "severity": "TEXT NOT NULL DEFAULT 'alarm'",
        "escalated": "INTEGER NOT NULL DEFAULT 0",
        "note": "TEXT",
    },
    "facility": {
        "human_held": "INTEGER NOT NULL DEFAULT 0",
        # Site registry (added 2026-08-20). All nullable: an existing database
        # has no idea where its sites are, and a site with no coordinates is
        # simply not plotted on the map rather than being plotted wrongly.
        "address": "TEXT",
        "municipality": "TEXT",
        "province": "TEXT",
        "latitude": "REAL",
        "longitude": "REAL",
        "plant_type": "TEXT",
        "capacity_mw": "REAL",
        "commissioned_on": "DATE",
        "client": "TEXT",
        "contact_name": "TEXT",
        "contact_phone": "TEXT",
        "notes": "TEXT",
        # Null = active. Sites are decommissioned, never deleted — see the
        # Facility model for why.
        "decommissioned_on": "DATE",
    },
    # Brute-force lockout, added 2026-08-22 (see app/rate_limit.py).
    "accessevent": {
        # Nullable with no default so pre-existing rows stay None and
        # models.event_kind() derives their kind from `success` — filling them
        # with 'failure' would retroactively relabel every past success.
        "kind": "TEXT",
    },
}

# Columns the lockout state needs on `user`. Merged into the `user` entry
# above rather than written inline there, purely so this addition reads as one
# unit; the migration pass sees a single flat dict either way.
_SQLITE_COLUMN_MIGRATIONS["user"].update({
    "failed_lockouts": "INTEGER NOT NULL DEFAULT 0",
    "locked_at": "DATETIME",
})


def init_db() -> None:
    """Creates any tables that don't exist yet, then patches in any newly
    added columns on existing SQLite tables. Safe to call every startup."""
    SQLModel.metadata.create_all(engine)
    _run_sqlite_column_migrations()


def _run_sqlite_column_migrations() -> None:
    if not DATABASE_URL.startswith("sqlite"):
        return
    with engine.begin() as conn:
        for table, columns in _SQLITE_COLUMN_MIGRATIONS.items():
            existing = {row[1] for row in conn.exec_driver_sql(f'PRAGMA table_info("{table}")')}
            if not existing:
                continue  # brand-new table — create_all already gave it every column
            for name, ddl in columns.items():
                if name not in existing:
                    conn.exec_driver_sql(f'ALTER TABLE "{table}" ADD COLUMN {name} {ddl}')


def get_session():
    """FastAPI dependency that yields a database session for the
    duration of a single request, then closes it."""
    with Session(engine) as session:
        yield session
