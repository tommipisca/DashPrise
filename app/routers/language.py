"""Language switcher: sets the `lang` cookie and redirects back.

Kept as a plain server-side POST (progressive enhancement, same as logout):
the header's language form works with no JavaScript. The chosen locale is a
UI preference, not user data, so it lives in its own cookie rather than the
session — which also means it works before login, on the login page itself.
"""

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ..i18n import DEFAULT_LOCALE, LOCALE_COOKIE, SUPPORTED_LOCALES

router = APIRouter()

# Remember the choice for a year; it's just a display preference.
_COOKIE_MAX_AGE = 60 * 60 * 24 * 365


def _safe_next(next_path: str) -> str:
    """Only allow redirecting back to a local path — never an absolute or
    protocol-relative URL, which would be an open redirect."""
    if next_path.startswith("/") and not next_path.startswith("//"):
        return next_path
    return "/"


@router.post("/language")
def set_language(request: Request, lang: str = Form(...), next: str = Form("/")):
    locale = lang if lang in SUPPORTED_LOCALES else DEFAULT_LOCALE
    response = RedirectResponse(url=_safe_next(next), status_code=303)
    response.set_cookie(
        LOCALE_COOKIE,
        locale,
        max_age=_COOKIE_MAX_AGE,
        samesite="lax",
        httponly=True,
    )
    return response
