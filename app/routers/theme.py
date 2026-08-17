"""Theme switcher: sets the `theme` cookie (light/dark) and redirects back.

Server-side and progressive-enhancement, exactly like the language switcher
(routers/language.py): the header's theme form works with no JavaScript, and
because the server stamps `<html data-theme>` from the cookie there's no
flash of the wrong theme on load. With no cookie set, the UI follows the OS
via CSS `prefers-color-scheme`.
"""

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ..i18n import SUPPORTED_THEMES, THEME_COOKIE

router = APIRouter()

_COOKIE_MAX_AGE = 60 * 60 * 24 * 365


def _safe_next(next_path: str) -> str:
    if next_path.startswith("/") and not next_path.startswith("//"):
        return next_path
    return "/"


@router.post("/theme")
def set_theme(request: Request, theme: str = Form(...), next: str = Form("/")):
    value = theme if theme in SUPPORTED_THEMES else "light"
    response = RedirectResponse(url=_safe_next(next), status_code=303)
    response.set_cookie(
        THEME_COOKIE,
        value,
        max_age=_COOKIE_MAX_AGE,
        samesite="lax",
        httponly=True,
    )
    return response
