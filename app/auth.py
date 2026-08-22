"""Authentication and role-based access control.

DashPrise uses simple cookie-based sessions (via Starlette's
SessionMiddleware, registered in main.py) rather than JWTs or an external
auth provider — appropriate for a self-hosted internal tool with no need
for cross-service tokens. Only a user's numeric id is ever stored in the
session; everything else is looked up fresh from the database on each
request, so revoking/changing an account takes effect immediately instead
of waiting for a token to expire.
"""

from datetime import datetime, timezone
from typing import Optional

from fastapi import Depends, HTTPException, Request
from passlib.context import CryptContext
from sqlmodel import Session

from .config import LAST_SEEN_KEY, SESSION_IDLE_TIMEOUT
from .database import get_session
from .models import Role, User

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

SESSION_USER_KEY = "user_id"


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


# A valid bcrypt hash of a throwaway password, computed once at import so
# the login route can run a real verification even when no account
# matches the submitted email. See dummy_verify() for why.
_DUMMY_PASSWORD_HASH = pwd_context.hash("dummy-password-for-timing-equalization")


def dummy_verify() -> None:
    """Run a throwaway password verification that costs the same as a real
    one.

    The login route already returns an identical error *message* whether
    the email is unknown or the password is wrong (see routers/auth.py),
    so it can't be used to enumerate accounts by reading the response.
    But if it simply skipped the (deliberately slow) bcrypt check when no
    account matched, the "no such account" path would answer noticeably
    faster than the "wrong password" one — a timing side-channel that
    would leak exactly the same information the identical message hides.
    Calling this on the no-account path keeps the two paths comparable.
    """
    verify_password("not-the-real-password", _DUMMY_PASSWORD_HASH)


class NotAuthenticatedException(Exception):
    """Raised by require_user()/require_role() when no one is logged in.

    FastAPI dependencies can't redirect a request by themselves — only a
    route handler's return value becomes the response, and a dependency
    can only stop the request by raising. So this gets raised here, then
    turned into an actual redirect to /login by the exception handler
    registered in main.py. The net effect is the same as Flask's
    @login_required decorators, just built from FastAPI's own pieces.
    """


def _idle_expired(request: Request) -> bool:
    """Whether this session has gone untouched past the idle timeout.

    The timeout is enforced here rather than by the cookie's own lifetime
    because a cookie can only express "expires at a fixed time", not "expires
    after a period of inactivity". Both are used: config.SESSION_MAX_AGE caps
    the total life of the cookie, this caps the gap between two requests.

    Sliding, not fixed: every authenticated request pushes the deadline out,
    so someone working all day is never interrupted, while a machine left
    signed in and walked away from stops being signed in.
    """
    last_seen = request.session.get(LAST_SEEN_KEY)
    now = datetime.now(timezone.utc).timestamp()

    if last_seen is None:
        # A session predating this field, or one just created. Start the
        # clock rather than treating the absence as expiry — logging everyone
        # out on deploy would be a rude way to ship a security improvement.
        request.session[LAST_SEEN_KEY] = now
        return False

    if now - last_seen > SESSION_IDLE_TIMEOUT.total_seconds():
        return True

    request.session[LAST_SEEN_KEY] = now
    return False


def get_current_user(
    request: Request, session: Session = Depends(get_session)
) -> Optional[User]:
    """Returns the logged-in User for this request, or None if nobody's
    logged in. Safe to depend on from routes that behave differently for
    visitors vs. logged-in users (e.g. the login page itself), unlike
    require_user() below, which forces a login."""
    user_id = request.session.get(SESSION_USER_KEY)
    if user_id is None:
        return None

    if _idle_expired(request):
        # Clear it rather than just returning None: leaving the stale user_id
        # in the cookie would re-run this check on every subsequent request
        # and, worse, leave a still-valid signed session sitting in a browser
        # the app has already decided to sign out.
        request.session.clear()
        return None

    return session.get(User, user_id)


def require_user(user: Optional[User] = Depends(get_current_user)) -> User:
    """Dependency for any route that requires someone to be logged in,
    regardless of role. Use as: user: User = Depends(require_user)"""
    if user is None:
        raise NotAuthenticatedException()
    return user


def require_role(*allowed_roles: Role):
    """Dependency FACTORY for routes restricted to specific roles.

    Usage: user: User = Depends(require_role(Role.MANAGER))

    A logged-out visitor is redirected to /login (same as require_user);
    a logged-in user with the wrong role gets a 403 instead — they have
    an account, they're just not allowed to see this particular view.
    """

    def dependency(user: User = Depends(require_user)) -> User:
        if user.role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail="You don't have permission to view this page.",
            )
        return user

    return dependency
