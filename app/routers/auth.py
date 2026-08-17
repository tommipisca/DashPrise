"""Login / logout routes."""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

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
        return templates.TemplateResponse(
            request,
            "login.html",
            # Translation key, resolved in the template via t() — see
            # app/templating.py. Same message for both failure cases (no
            # such email / wrong password) to avoid account enumeration.
            {"error": "login.error_invalid", "user": None},
            status_code=401,
        )

    request.session[SESSION_USER_KEY] = user.id
    return RedirectResponse(url="/dashboard", status_code=303)


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)
