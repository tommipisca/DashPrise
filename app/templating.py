"""The one shared, i18n-aware Jinja2 templates instance.

Every router renders through this instance rather than constructing its own,
so a single context processor can inject the translation helper and the
current locale into EVERY template automatically — no route has to pass them
by hand. That injected context is:

  * ``t(key, **params)`` — translate a key into the request's locale
    (see app/i18n.py); e.g. ``{{ t("nav.logout") }}``.
  * ``locale`` — the resolved locale code ("en"/"it"), used for
    ``<html lang>`` and to mark the active language button.
  * ``supported_locales`` — for rendering the language switcher.
  * ``catalog`` — the whole current-locale catalog, handed to the client as
    ``window.I18N`` so app.js can translate its own generated strings.
"""

from fastapi.templating import Jinja2Templates

from .i18n import (
    SUPPORTED_LOCALES,
    catalog_for,
    resolve_locale,
    resolve_theme,
    translate,
)


def _i18n_context(request) -> dict:
    locale = resolve_locale(request)
    return {
        "locale": locale,
        "supported_locales": SUPPORTED_LOCALES,
        "t": lambda key, **params: translate(locale, key, **params),
        "catalog": catalog_for(locale),
        # Explicit theme override ("light"/"dark") or None to follow the OS.
        "theme": resolve_theme(request),
    }


templates = Jinja2Templates(
    directory="app/templates",
    context_processors=[_i18n_context],
)
