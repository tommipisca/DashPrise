"""Unit tests for the site-registry form logic (app/site_registry.py)."""

from datetime import date

from app.models import PlantType
from app.site_registry import validate_site_fields

# A point genuinely inside Toscana, reused as the "valid" baseline.
LIVORNO = ("43.5485", "10.3106")


def _fields(**overrides):
    base = {
        "name": "Centrale di prova",
        "region": "Toscana",
        "latitude": LIVORNO[0],
        "longitude": LIVORNO[1],
        "plant_type": "combined_cycle",
        "capacity_mw": "120",
        "commissioned_on": "2015-06-01",
    }
    base.update(overrides)
    return base


def test_accepts_a_well_formed_site_and_parses_its_values():
    errors, values = validate_site_fields(**_fields())
    assert errors == []
    assert values["latitude"] == 43.5485
    assert values["longitude"] == 10.3106
    assert values["plant_type"] is PlantType.COMBINED_CYCLE
    assert values["capacity_mw"] == 120.0
    assert values["commissioned_on"] == date(2015, 6, 1)


def test_name_is_required():
    errors, _ = validate_site_fields(**_fields(name="   "))
    assert "sites.error_name" in errors


def test_region_must_be_one_of_the_tracked_regions():
    # Sicilia is a real Italian region, but not one DashPrise tracks — and the
    # map has no clickable shape for it, so a site there could never be found.
    errors, _ = validate_site_fields(**_fields(region="Sicilia"))
    assert "sites.error_region" in errors


def test_coordinates_are_required_and_must_be_numbers():
    for bad in ("", "  ", "quarantatre"):
        errors, _ = validate_site_fields(**_fields(latitude=bad))
        assert "sites.error_coordinates" in errors, bad


def test_accepts_a_comma_as_decimal_separator():
    # An Italian keyboard and an Italian UI: 43,5485 is what people type.
    errors, values = validate_site_fields(**_fields(latitude="43,5485", longitude="10,3106"))
    assert errors == []
    assert values["latitude"] == 43.5485


def test_rejects_coordinates_outside_the_declared_region():
    # Brindisi's coordinates, filed under Toscana.
    errors, _ = validate_site_fields(**_fields(latitude="40.6327", longitude="17.9418"))
    assert "sites.error_outside_region" in errors


def test_rejects_coordinates_that_are_not_in_any_tracked_region():
    # Palermo: real place, no shape on this map.
    errors, _ = validate_site_fields(**_fields(latitude="38.1157", longitude="13.3615"))
    assert "sites.error_outside_region" in errors


def test_does_not_report_a_region_mismatch_when_the_coordinates_are_unusable():
    # One complaint per problem: unreadable coordinates shouldn't also produce
    # "outside the region", which would be confusing and untrue.
    errors, _ = validate_site_fields(**_fields(latitude="nonsense"))
    assert "sites.error_coordinates" in errors
    assert "sites.error_outside_region" not in errors


def test_optional_fields_may_be_left_empty():
    errors, values = validate_site_fields(
        **_fields(plant_type="", capacity_mw="", commissioned_on="")
    )
    assert errors == []
    assert values["plant_type"] is None
    assert values["capacity_mw"] is None
    assert values["commissioned_on"] is None


def test_capacity_must_be_a_positive_number_when_given():
    for bad in ("0", "-5", "molta"):
        errors, _ = validate_site_fields(**_fields(capacity_mw=bad))
        assert "sites.error_capacity" in errors, bad


def test_commissioning_date_must_be_a_real_date_when_given():
    for bad in ("2015-13-01", "01/06/2015", "soon"):
        errors, _ = validate_site_fields(**_fields(commissioned_on=bad))
        assert "sites.error_date" in errors, bad


def test_plant_type_must_be_a_known_kind_when_given():
    errors, _ = validate_site_fields(**_fields(plant_type="fusion_reactor"))
    assert "sites.error_plant_type" in errors


def test_reports_every_independent_problem_at_once():
    # The form re-renders with the errors listed, so finding them one save at
    # a time would be a miserable way to fill it in.
    errors, _ = validate_site_fields(
        **_fields(name="", region="Sicilia", capacity_mw="-1", commissioned_on="nope")
    )
    assert {"sites.error_name", "sites.error_region",
            "sites.error_capacity", "sites.error_date"} <= set(errors)


def test_text_values_are_trimmed():
    _, values = validate_site_fields(**_fields(name="  Centrale di prova  "))
    assert values["name"] == "Centrale di prova"
