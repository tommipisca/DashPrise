"""Unit tests for the map projection and region geometry (app/geo.py).

Two layers of check here, deliberately:

  * that `project()` reproduces the calibrated constants (pure arithmetic);
  * that every seeded site actually lands INSIDE its own region's polygon,
    tested against the real path data in `_italy_map.html`.

The second layer is the one that matters. The constants were fitted to that
specific SVG, so the projection and the map are coupled whether we like it or
not — this test is what turns that coupling from a silent assumption into a
failing test if either side changes (a re-generated map, an edited REGIONS
list, a nudged constant, or a seed site given wrong coordinates).

NB: the SVG parsing used to be duplicated here. It now lives in app/geo.py,
because the site-registry form needs the same polygons at runtime to reject a
site whose coordinates fall outside the region it claims to be in.
"""

import math

import pytest

from app.geo import (
    MAP_VIEWBOX,
    PROJECTION_CONSTANTS,
    is_on_map,
    project,
    region_containing,
    region_polygons,
    unproject,
)
from app.regions import REGIONS
from scripts.seed_facilities import SITES


# --- the projection itself --------------------------------------------------


def test_projects_known_localities_onto_the_calibrated_positions():
    # Values produced by scripts/calibrate_map_projection.py; if these move,
    # the constants moved and every seeded marker moved with them.
    for lat, lon, expected in (
        (45.0003, 7.6811, (54.4, 154.3)),
        (45.5279, 9.5153, (148.5, 116.1)),
        (43.5485, 10.3106, (189.2, 257.9)),
        (40.6327, 17.9418, (580.5, 458.7)),
    ):
        x, y = project(lat, lon)
        assert x == pytest.approx(expected[0], abs=0.1)
        assert y == pytest.approx(expected[1], abs=0.1)


def test_east_increases_x_and_north_decreases_y():
    # SVG's y axis points down, so further north must mean a *smaller* y.
    assert project(43.0, 14.0)[0] > project(43.0, 8.0)[0]
    assert project(46.0, 11.0)[1] < project(38.0, 11.0)[1]


def test_projection_is_linear_in_longitude():
    # Mercator distorts latitude, never longitude: equal longitude steps must
    # give equal x steps, which is what lets a single scale factor work.
    xs = [project(43.0, lon)[0] for lon in (8.0, 10.0, 12.0, 14.0)]
    steps = [b - a for a, b in zip(xs, xs[1:])]
    assert steps[0] == pytest.approx(steps[1]) == pytest.approx(steps[2])


def test_latitude_spacing_widens_northward_as_mercator_requires():
    # The distinguishing property of Mercator vs equirectangular, and the
    # reason the equirectangular fit was 20x worse.
    near_equator = project(36.0, 12.0)[1] - project(38.0, 12.0)[1]
    far_north = project(45.0, 12.0)[1] - project(47.0, 12.0)[1]
    assert far_north > near_equator


def test_rejects_coordinates_that_are_not_finite():
    with pytest.raises(ValueError):
        project(float("nan"), 12.0)
    with pytest.raises(ValueError):
        project(43.0, float("inf"))


def test_rejects_latitudes_at_the_poles_where_mercator_diverges():
    with pytest.raises(ValueError):
        project(90.0, 12.0)
    with pytest.raises(ValueError):
        project(-90.0, 12.0)


# --- the inverse, used by the registry form's click-to-place map -----------


def test_unproject_round_trips_with_project():
    for lat, lon in ((45.0003, 7.6811), (40.4644, 17.2470), (43.2333, 10.8667)):
        back_lat, back_lon = unproject(*project(lat, lon))
        assert back_lat == pytest.approx(lat, abs=1e-9)
        assert back_lon == pytest.approx(lon, abs=1e-9)


def test_project_round_trips_with_unproject_the_other_way_round():
    for x, y in ((100.0, 200.0), (500.0, 600.0), (305.0, 396.5)):
        back_x, back_y = project(*unproject(x, y))
        assert back_x == pytest.approx(x, abs=1e-9)
        assert back_y == pytest.approx(y, abs=1e-9)


def test_projection_constants_describe_the_live_projection():
    # These are handed to the browser so the registry form can convert a click
    # into coordinates. If they ever stopped matching project(), the form
    # would place markers somewhere the server disagrees with.
    c = PROJECTION_CONSTANTS
    lat, lon = 43.0, 12.0
    merc = -math.degrees(math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)))
    assert c["x_scale"] * lon + c["x_offset"] == pytest.approx(project(lat, lon)[0])
    assert c["y_scale"] * merc + c["y_offset"] == pytest.approx(project(lat, lon)[1])
    assert c["viewbox"] == list(MAP_VIEWBOX)


# --- region geometry, read from the real map -------------------------------


def test_region_polygons_cover_every_tracked_region():
    polygons = region_polygons()
    assert set(polygons) == set(REGIONS)
    for region, rings in polygons.items():
        assert rings, region
        assert all(len(ring) >= 3 for ring in rings), region


def test_region_containing_identifies_the_right_region():
    for name, region, lat, lon in (
        ("Moncalieri", "Piemonte", 45.0003, 7.6811),
        ("Livorno", "Toscana", 43.5485, 10.3106),
        ("Brindisi", "Puglia", 40.6327, 17.9418),
    ):
        assert region_containing(lat, lon) == region, name


def test_region_containing_returns_none_outside_the_tracked_regions():
    assert region_containing(45.4642, 9.1900) == "Lombardia"  # sanity: inside
    assert region_containing(38.1157, 13.3615) is None  # Palermo — not tracked
    assert region_containing(41.9028, 12.4964) == "Lazio"
    assert region_containing(48.8566, 2.3522) is None  # Paris — off the map


def test_every_seeded_site_lands_inside_its_own_region():
    misplaced = [
        f"{s['name']} ({s['region']}) -> {region_containing(s['latitude'], s['longitude'])}"
        for s in SITES
        if region_containing(s["latitude"], s["longitude"]) != s["region"]
    ]
    assert not misplaced, "sites outside their region: " + "; ".join(misplaced)


def test_every_seeded_site_lands_inside_the_map_viewbox():
    for site in SITES:
        assert is_on_map(*project(site["latitude"], site["longitude"])), site["name"]


def test_seed_covers_every_tracked_region_and_carries_coordinates():
    assert {s["region"] for s in SITES} == set(REGIONS)
    for site in SITES:
        assert -90 < site["latitude"] < 90
        assert -180 <= site["longitude"] <= 180
        assert math.isfinite(site["capacity_mw"]) and site["capacity_mw"] > 0
