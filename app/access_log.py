"""Access-log recording and querying (part of the admin module).

Every login attempt is recorded via record_access_event() from the login
route; the admin log view reads them back with recent_events(). Kept out of
the route code so the logic stays small and unit-testable.
"""

from sqlmodel import Session, select

from .models import AccessEvent

# How many events the admin log page shows (newest first). Pagination is
# intentionally out of scope for now — see CLAUDE.md.
DEFAULT_LIMIT = 200


def record_access_event(session: Session, *, email, success, user_id=None, ip=None,
                        kind=None):
    """Persist one login attempt. Returns the stored event.

    `kind` distinguishes a genuine failure from an attempt the brute-force
    lockout already refused (see app/rate_limit.py); it defaults from
    `success` so existing callers keep working unchanged. The distinction
    matters because only genuine failures count toward a lockout.
    """
    if kind is None:
        kind = "success" if success else "failure"
    event = AccessEvent(email=email, success=success, user_id=user_id, ip=ip,
                        kind=kind)
    session.add(event)
    session.commit()
    session.refresh(event)
    return event


def recent_events(session: Session, limit: int = DEFAULT_LIMIT):
    """The most recent access events, newest first (id breaks ties for
    events recorded within the same instant)."""
    return session.exec(
        select(AccessEvent)
        .order_by(AccessEvent.timestamp.desc(), AccessEvent.id.desc())
        .limit(limit)
    ).all()


def client_ip(request):
    """Best-effort client IP. On a direct LAN connection request.client.host
    is the real client; behind a reverse proxy you would instead read a
    *validated* X-Forwarded-For header (not done here — internal/direct use,
    and blindly trusting that header is spoofable)."""
    return request.client.host if request.client else None
