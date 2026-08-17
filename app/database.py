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


def init_db() -> None:
    """Creates any tables that don't exist yet. Safe to call every
    startup: existing tables are left untouched."""
    SQLModel.metadata.create_all(engine)


def get_session():
    """FastAPI dependency that yields a database session for the
    duration of a single request, then closes it."""
    with Session(engine) as session:
        yield session
