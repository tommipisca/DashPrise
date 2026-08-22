"""Login / logout routes."""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from .. import rate_limit
from ..access_log import client_ip, record_access_event
from ..auth import (
    SESSION_USER_KEY,
    dummy_verify,
    get_current_user,
    verify_password,
)
from ..database import get_session
from ..models import User
from ..templating import templates

router = APIRouter()


def _login_error(request, message_key, *, status_code=401, retry_after_minutes=None):
    """Re-render the login form with an error. One helper because every
    failure path must produce an identically-shaped response — see the
    account-enumeration note in login_submit()."""
    return templates.TemplateResponse(
        request,
        "login.html",
        {
            "error": message_key,
            "error_minutes": retry_after_minutes,
            "user": None,
        },
        status_code=status_code,
    )


@router.get("/login")
def login_form(request: Request, user: User | None = Depends(get_current_user)):
    if user is not None:
        # Already logged in — no reason to show the login form again.
        return RedirectResponse(url="/dashboard", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"error": None, "user": None})


@router.post("/login")
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    session: Session = Depends(get_session),
):
    user = session.exec(select(User).where(User.email == email)).first()
    ip = client_ip(request)

    # Brute-force check FIRST, before the password is even looked at: a
    # correct password must not open a locked account. The check is read-only,
    # so running it on every attempt has no side effects.
    #
    # Note that `user` may be None here and that deliberately does not change
    # the outcome — the temporary lockout is counted from the access log by
    # submitted address, so an address with no account locks out exactly like
    # one that has an account. Without that, the lockout would answer the
    # question "does this address have an account?" that the identical error
    # message and dummy_verify() exist to keep unanswerable.
    block = rate_limit.check_login_allowed(
        session, email=email, ip=ip, user=user)
    if block is not None:
        # Recorded as "blocked" rather than "failure": the admin needs to see
        # an attack in progress, but these must not count toward the lockout
        # that produced them, or the window could never lapse.
        record_access_event(session, email=email, success=False, ip=ip,
                            user_id=user.id if user else None,
                            kind=rate_limit.KIND_BLOCKED)
        return _login_error(request, block.message_key, status_code=429,
                            retry_after_minutes=block.retry_after_minutes)

    # Deliberately the same error message whether the email doesn't
    # exist or the password is wrong — distinguishing the two would let
    # someone probe which company email addresses have DashPrise
    # accounts. When there's no matching user we still run a dummy verify
    # (see auth.dummy_verify) so the two cases also take about the same
    # time, closing the timing side-channel the identical message opens.
    if user is None:
        dummy_verify()
        password_ok = False
    else:
        password_ok = verify_password(password, user.hashed_password)

    if not password_ok:
        # Record the failed attempt (with the email entered) for the admin
        # access log — the admin needs to see failures, even though the user
        # gets the same message whether the email exists or not.
        record_access_event(session, email=email, success=False, ip=ip,
                            kind=rate_limit.KIND_FAILURE)
        # Applied after the event is written so this attempt is counted. May
        # trip the lockout and, on a second consecutive one, lock the account
        # until an admin clears it.
        if rate_limit.note_failed_attempt(
                session, email=email, ip=ip, user=user):
            # This attempt was the one that tripped it. Tell them so instead
            # of leaving them to discover it on the next try — the message is
            # identical for a real and an unknown address, so it leaks
            # nothing.
            return _login_error(
                request, rate_limit.MESSAGE_TEMPORARY, status_code=429,
                retry_after_minutes=int(
                    rate_limit.EMAIL_WINDOW.total_seconds() // 60),
            )
        # Translation key, resolved in the template via t() — see
        # app/templating.py. Same message for both failure cases (no
        # such email / wrong password) to avoid account enumeration.
        return _login_error(request, "login.error_invalid")

    record_access_event(session, email=email, success=True, user_id=user.id, ip=ip,
                        kind=rate_limit.KIND_SUCCESS)
    # Proving you know the password ends the consecutive-lockout streak.
    rate_limit.note_successful_login(session, user)
    request.session[SESSION_USER_KEY] = user.id
    return RedirectResponse(url="/dashboard", status_code=303)


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)
