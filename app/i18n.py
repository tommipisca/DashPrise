"""Lightweight internal internationalisation (i18n) for DashPrise.

A single hand-authored JSON catalog per locale (app/translations/{en,it}.json)
is the ONE source of truth, shared by both sides of the app:

  * the server renders Jinja2 templates through a `t()` helper injected by
    app/templating.py's context processor;
  * the client receives the current locale's catalog as `window.I18N` and
    mirrors the same lookup/interpolation/plural logic in app/static/app.js.

No external i18n library and no machine translation — see CLAUDE.md for why
(the app has a significant client-rendered part that gettext covers poorly,
and two hand-maintained catalogs are simpler and just as correct here).

The pure negotiation/lookup functions (`negotiate_locale`, `translate`) take
plain values rather than a Request, so they're trivial to unit-test; the
thin `resolve_locale(request)` wrapper is the only I/O-aware piece.
"""

import json
from pathlib import Path

SUPPORTED_LOCALES = ("en", "it")
DEFAULT_LOCALE = "en"

# Name of the cookie the language switcher sets (see routers/language.py).
LOCALE_COOKIE = "lang"

# The theme override cookie (routers/theme.py). When absent, the UI follows
# the OS via CSS prefers-color-scheme; "light"/"dark" force one explicitly.
THEME_COOKIE = "theme"
SUPPORTED_THEMES = ("light", "dark")

_TRANSLATIONS_DIR = Path(__file__).parent / "translations"


def _load_catalogs() -> dict:
    catalogs = {}
    for locale in SUPPORTED_LOCALES:
        with open(_TRANSLATIONS_DIR / f"{locale}.json", encoding="utf-8") as f:
            catalogs[locale] = json.load(f)
    return catalogs


# Loaded once at import: the catalogs are small and static for a given
# deployment. Restart to pick up edits (same as any code change).
CATALOGS = _load_catalogs()


def catalog_for(locale: str) -> dict:
    """The whole catalog for a locale — handed to the client as window.I18N."""
    return CATALOGS.get(locale, CATALOGS[DEFAULT_LOCALE])


def _parse_accept_language(header: str) -> list:
    """Language subtags from an Accept-Language header, most-preferred first.

    "it-IT,it;q=0.9,en-US;q=0.8" -> ["it", "it", "en"]. Region subtags are
    dropped ("it-IT" -> "it") and entries are ordered by their q-value
    (defaulting to 1.0), ties keeping the header's original order.
    """
    items = []
    for part in header.split(","):
        part = part.strip()
        if not part:
            continue
        token, _, params = part.partition(";")
        lang = token.strip().lower().split("-")[0]
        if not lang:
            continue
        quality = 1.0
        params = params.strip()
        if params.startswith("q="):
            try:
                quality = float(params[2:])
            except ValueError:
                quality = 0.0
        items.append((quality, len(items), lang))
    items.sort(key=lambda item: (-item[0], item[1]))
    return [lang for _, _, lang in items]


def negotiate_locale(cookie_value: str = None, accept_language: str = None) -> str:
    """Pick a locale: an explicit, valid cookie wins; otherwise the first
    supported language from the Accept-Language header; otherwise the
    default. Pure (no Request) so it's easy to test."""
    if cookie_value in SUPPORTED_LOCALES:
        return cookie_value
    for lang in _parse_accept_language(accept_language or ""):
        if lang in SUPPORTED_LOCALES:
            return lang
    return DEFAULT_LOCALE


def resolve_locale(request) -> str:
    """negotiate_locale() applied to a Starlette/FastAPI Request."""
    return negotiate_locale(
        cookie_value=request.cookies.get(LOCALE_COOKIE),
        accept_language=request.headers.get("accept-language"),
    )


def resolve_theme(request):
    """The explicit theme override from the cookie ("light"/"dark"), or None
    to let the UI follow the OS (CSS prefers-color-scheme)."""
    theme = request.cookies.get(THEME_COOKIE)
    return theme if theme in SUPPORTED_THEMES else None


def _lookup(locale: str, key: str):
    """The raw catalog value for a key: the requested locale, then the
    default locale, then the key itself (so a missing translation shows up
    verbatim instead of crashing)."""
    if key in CATALOGS.get(locale, {}):
        return CATALOGS[locale][key]
    return CATALOGS.get(DEFAULT_LOCALE, {}).get(key, key)


def translate(locale: str, key: str, count: int = None, **params) -> str:
    """Translate `key` into `locale`.

    Supports {placeholder} interpolation and, when the catalog value is a
    {"one": ..., "other": ...} object, plural selection driven by `count`
    (count == 1 -> "one", otherwise "other"). A missing placeholder returns
    the raw string rather than raising, on the same "degrade visibly, never
    crash" principle as a missing key.
    """
    value = _lookup(locale, key)

    if isinstance(value, dict):
        form = "one" if count == 1 else "other"
        value = value.get(form) or value.get("other") or key

    if count is not None:
        params.setdefault("count", count)

    try:
        return value.format(**params)
    except (KeyError, IndexError):
        return value
