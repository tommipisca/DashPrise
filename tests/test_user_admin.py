"""Unit tests for the admin user-management guards (app/user_admin.py).

The last-admin / count logic runs against a throwaway in-memory database;
the field validation is pure.
"""

import pytest
from sqlmodel import Session, SQLModel, create_engine

from app.models import Role, User
from app.user_admin import count_admins, is_last_admin, validate_user_fields


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _add(session, email, role):
    user = User(email=email, full_name="Test", hashed_password="x", role=role)
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


# --- last-admin protection ------------------------------------------------

def test_count_admins(session):
    _add(session, "a@x.test", Role.ADMIN)
    _add(session, "m@x.test", Role.MANAGER)
    assert count_admins(session) == 1


def test_is_last_admin_true_when_only_one(session):
    admin = _add(session, "a@x.test", Role.ADMIN)
    assert is_last_admin(session, admin) is True


def test_is_last_admin_false_with_two(session):
    admin = _add(session, "a@x.test", Role.ADMIN)
    _add(session, "b@x.test", Role.ADMIN)
    assert is_last_admin(session, admin) is False


def test_non_admin_is_never_last_admin(session):
    manager = _add(session, "m@x.test", Role.MANAGER)
    assert is_last_admin(session, manager) is False


# --- field validation -----------------------------------------------------

def test_valid_fields_pass():
    assert validate_user_fields("a@b.test", "Name", "secret12", password_required=True) == []


def test_email_required():
    assert "admin.error_email_required" in validate_user_fields(
        "  ", "Name", "secret12", password_required=True
    )


def test_email_must_look_like_email():
    assert "admin.error_email_invalid" in validate_user_fields(
        "nope", "Name", "secret12", password_required=True
    )


def test_name_required():
    assert "admin.error_name_required" in validate_user_fields(
        "a@b.test", "", "secret12", password_required=True
    )


def test_password_too_short():
    assert "admin.error_password_short" in validate_user_fields(
        "a@b.test", "Name", "short", password_required=True
    )


def test_blank_password_ok_when_optional():
    # Edit flow: blank password means "leave it unchanged".
    assert validate_user_fields("a@b.test", "Name", "", password_required=False) == []


def test_provided_password_still_validated_when_optional():
    assert "admin.error_password_short" in validate_user_fields(
        "a@b.test", "Name", "abc", password_required=False
    )
