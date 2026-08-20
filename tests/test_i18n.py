"""Unit tests for the pure i18n logic (app/i18n.py).

These cover locale negotiation and the translate() function without touching
HTTP — the Request-aware wrapper resolve_locale() is exercised in the browser
smoke test instead.
"""

from app.i18n import (
    DEFAULT_LOCALE,
    _parse_accept_language,
    negotiate_locale,
    translate,
)


# --- negotiate_locale ---------------------------------------------------

def test_valid_cookie_wins_over_header():
    assert negotiate_locale(cookie_value="it", accept_language="en-US,en") == "it"


def test_invalid_cookie_is_ignored():
    # A stale/garbage cookie value falls through to header negotiation.
    assert negotiate_locale(cookie_value="fr", accept_language="it,en") == "it"


def test_header_used_when_no_cookie():
    assert negotiate_locale(accept_language="it-IT,it;q=0.9,en;q=0.8") == "it"


def test_first_supported_header_language_wins():
    # French is unsupported and highest-q, so English (next supported) wins.
    assert negotiate_locale(accept_language="fr;q=1.0,en;q=0.7") == "en"


def test_falls_back_to_default_when_nothing_matches():
    assert negotiate_locale(cookie_value=None, accept_language="fr,de") == DEFAULT_LOCALE
    assert negotiate_locale() == DEFAULT_LOCALE


def test_accept_language_ordered_by_quality():
    # Lower q first in the header, but higher q should be preferred.
    assert _parse_accept_language("en;q=0.2,it;q=0.9")[0] == "it"


# --- translate ----------------------------------------------------------

def test_basic_lookup_per_locale():
    assert translate("en", "nav.logout") == "Log out"
    assert translate("it", "nav.logout") == "Esci"


def test_interpolation():
    assert translate("en", "dashboard.filtered_to", region="Puglia") == "Filtered to Puglia"
    assert translate("it", "dashboard.filtered_to", region="Puglia") == "Filtrato per Puglia"


def test_plural_selection():
    assert translate("en", "common.site_count", count=1) == "1 site"
    assert translate("en", "common.site_count", count=3) == "3 sites"
    assert translate("it", "common.site_count", count=1) == "1 sito"
    assert translate("it", "common.site_count", count=2) == "2 siti"


def test_missing_key_returns_the_key():
    assert translate("en", "nope.not_here") == "nope.not_here"


def test_missing_translation_falls_back_to_default_locale():
    # Simulate a key only present in the default (en) catalog by monkeypatching.
    from app import i18n

    i18n.CATALOGS["it"]["_test_only_en"] = None
    del i18n.CATALOGS["it"]["_test_only_en"]
    i18n.CATALOGS["en"]["_test_only_en"] = "English only"
    try:
        assert translate("it", "_test_only_en") == "English only"
    finally:
        del i18n.CATALOGS["en"]["_test_only_en"]


def test_missing_placeholder_does_not_crash():
    # Interpolation with a placeholder we didn't supply returns the raw string.
    assert translate("en", "dashboard.filtered_to") == "Filtered to {region}"


# --- catalog parity -------------------------------------------------------

def test_catalogs_have_identical_key_sets():
    """A key present in one catalog and missing from the other renders as a
    raw key ("devices.title") for half the users. Cheap to check, and easy to
    get wrong when a whole module's worth of strings is added at once."""
    import json
    from pathlib import Path

    base = Path(__file__).resolve().parent.parent / "app" / "translations"
    en = json.loads((base / "en.json").read_text(encoding="utf-8"))
    it = json.loads((base / "it.json").read_text(encoding="utf-8"))
    assert set(en) == set(it), {
        "only_in_en": sorted(set(en) - set(it)),
        "only_in_it": sorted(set(it) - set(en)),
    }
