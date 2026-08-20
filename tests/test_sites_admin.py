"""Structural tests for the manager's site registry (app/routers/sites_admin.py).

The repo's convention is to test the rules rather than drive HTTP, so most of
this inspects the router rather than calling it. The route-ORDER test is the
exception worth explaining: it captures a fact that only exists at the level of
the assembled application, and that no unit test of either router could catch.
"""

from app.models import Facility, Role
from app.routers import sites_admin
from app.site_registry import validate_site_fields


# --- who may reach the registry -------------------------------------------


def test_the_registry_belongs_to_the_manager_alone():
    # Not the admin: a site's status comes from an external system, but which
    # contract we took on and where is a business decision the manager owns.
    # The admin is deliberately non-operational apart from office devices.
    assert sites_admin.MANAGE_ROLES == (Role.MANAGER,)


def test_every_registry_route_is_guarded_by_that_same_tuple():
    # Guards the copy-paste failure of adding a route without its dependency.
    source = (sites_admin.__file__).replace(".pyc", ".py")
    with open(source, encoding="utf-8") as fh:
        text = fh.read()
    assert text.count("require_role(*MANAGE_ROLES)") == text.count("@router.")


# --- the route-order trap --------------------------------------------------


def test_manage_routes_are_registered_before_the_site_detail_route():
    """`/dashboard/sites/manage` must not be swallowed by `/dashboard/sites/{id}`.

    routers/dashboard.py owns `/dashboard/sites/{facility_id}` with an int path
    parameter. FastAPI matches routes in registration order and does NOT fall
    through when the type doesn't fit — so if the detail route came first, the
    manage page would be answered with a 422 rather than reaching its handler.

    main.py includes the registry router first for exactly this reason. This
    test fails if anyone reorders the includes, which is otherwise a silent
    break that only shows up by clicking the page.
    """
    from app.main import app

    paths = [getattr(route, "path", "") for route in app.routes]
    manage = paths.index("/dashboard/sites/manage")
    detail = paths.index("/dashboard/sites/{facility_id}")
    assert manage < detail, (
        "the registry router must be included before the dashboard router; "
        f"manage at {manage}, detail at {detail}"
    )


def test_the_detail_route_still_exists_under_its_own_path():
    # Cheap guard against "fixing" the ordering by renaming the other route.
    from app.main import app

    paths = {getattr(route, "path", "") for route in app.routes}
    assert "/dashboard/sites/{facility_id}" in paths
    assert "/dashboard/sites/manage/new" in paths
    assert "/dashboard/sites/manage/{facility_id}/decommission" in paths
    assert "/dashboard/sites/manage/{facility_id}/reinstate" in paths


# --- the form's field list --------------------------------------------------


def test_validated_values_are_all_real_facility_columns():
    # create_site does Facility(**values); a key that isn't a column would blow
    # up at runtime on the happy path, which is the worst place to find out.
    _, values = validate_site_fields(
        name="X", region="Toscana", latitude="43.5485", longitude="10.3106"
    )
    columns = set(Facility.model_fields)
    assert set(values) <= columns, set(values) - columns


def test_every_form_field_is_understood_by_the_validator():
    # The template posts FORM_FIELDS; the validator must accept all of them as
    # keyword arguments, or a save raises TypeError.
    submitted = {field: "" for field in sites_admin.FORM_FIELDS}
    submitted.update(name="X", region="Toscana", latitude="43.5485", longitude="10.3106")
    errors, _ = validate_site_fields(**submitted)
    assert errors == []


def test_form_values_round_trip_from_a_stored_site():
    facility = Facility(
        name="Centrale di prova", region="Toscana",
        latitude=43.5485, longitude=10.3106, capacity_mw=120.0,
    )
    values = sites_admin._values_from(facility)
    assert set(values) == set(sites_admin.FORM_FIELDS)
    # %g formatting, so a float doesn't come back as 43.548500000000004.
    assert values["latitude"] == "43.5485"
    assert values["capacity_mw"] == "120"
    # Unset optional fields render as empty strings, never as "None".
    assert values["client"] == ""
    assert values["commissioned_on"] == ""
