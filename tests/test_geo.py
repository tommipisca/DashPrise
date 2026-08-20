"""Unit tests for the map projection (app/geo.py).

Two layers of check here, deliberately:

  * that `project()` reproduces the calibrated constants (pure arithmetic);
  * that every seeded site actually lands INSIDE its own region's polygon in
    `_italy_map.html` (point-in-polygon against the real SVG path data).

The second layer is the one that matters. The constants were fitted to that
specific SVG, so the projection and the map are coupled whether we like it or
not — this test is what turns that coupling from a silent assumption into a
failing test if either side changes (a re-generated map, an edited REGIONS
list, a nudged constant, or a seed site given wrong coordinates).
"""

import math
import re
from pathlib import Path

import pytest

from app.geo import MAP_VIEWBOX, project
from scripts.seed_facilities import SITES

MAP_TEMPLATE = Path(__file__).resolve().parent.parent / "app" / "templates" / "_italy_map.html"


# --- helpers: read the region polygons back out of the SVG ------------------


def _parse_paths(html):
    """Yield (data-region or None, d) for every <path> in the map.

    The lookbehind matters: a naive `d="..."` also matches the tail of
    `aria-pressed="false"`, which silently hands back a 5-character `d`.
    """
    for tag in re.finditer(r"<path\b([^>]*)>", html, re.S):
        attrs = tag.group(1)
        d = re.search(r'(?<![A-Za-z-])d="([^"]+)"', attrs, re.S)
        if d is None:
            continue
        region = re.search(r'data-region="([^"]+)"', attrs)
        yield (region.group(1) if region else None), d.group(1)


def _subpaths(d):
    """Absolute point rings for a path built only from 'm' and 'z'.

    A lowercase 'm' moveto is relative to the CURRENT POINT, so the running
    position carries across subpaths rather than resetting — otherwise every
    region with islands (Toscana, Lazio) comes out somewhere off the map.
    """
    rings = []
    x = y = 0.0
    for chunk in re.split(r"[mM]", d):
        chunk = chunk.strip().rstrip("zZ").strip()
        if not chunk:
            continue
        nums = [float(n) for n in re.findall(r"-?\d*\.?\d+(?:e-?\d+)?", chunk)]
        pts = []
        for i in range(0, len(nums) - 1, 2):
            x += nums[i]
            y += nums[i + 1]
            pts.append((x, y))
        if len(pts) >= 3:
            rings.append(pts)
    return rings


def _point_in_rings(point, rings):
    """Even-odd ray casting across every ring of the shape."""
    px, py = point
    crossings = 0
    for ring in rings:
        for i, (x0, y0) in enumerate(ring):
            x1, y1 = ring[(i + 1) % len(ring)]
            if (y0 > py) != (y1 > py):
                x_at = x0 + (py - y0) / (y1 - y0) * (x1 - x0)
                if x_at > px:
                    crossings += 1
    return crossings % 2 == 1


@pytest.fixture(scope="module")
def region_shapes():
    html = MAP_TEMPLATE.read_text(encoding="utf-8")
    return {
        region: _subpaths(d)
        for region, d in _parse_paths(html)
        if region is not None
    }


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
    west_x, _ = project(43.0, 8.0)
    east_x, _ = project(43.0, 14.0)
    assert east_x > west_x

    _, north_y = project(46.0, 11.0)
    _, south_y = project(38.0, 11.0)
    assert north_y < south_y


def test_projection_is_linear_in_longitude():
    # Mercator distorts latitude, never longitude: equal longitude steps must
    # give equal x steps, which is what lets a single scale factor work.
    xs = [project(43.0, lon)[0] for lon in (8.0, 10.0, 12.0, 14.0)]
    steps = [b - a for a, b in zip(xs, xs[1:])]
    assert steps[0] == pytest.approx(steps[1]) == pytest.approx(steps[2])


def test_latitude_spacing_widens_northward_as_mercator_requires():
    # The distinguishing property of Mercator vs equirectangular, and the
    # reason the equirectangular fit was 20x worse: a degree of latitude
    # occupies more of the map the further north you go.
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


# --- the coupling to the actual map ----------------------------------------


def test_every_seeded_site_lands_inside_its_own_region_polygon(region_shapes):
    misplaced = []
    for site in SITES:
        point = project(site["latitude"], site["longitude"])
        rings = region_shapes[site["region"]]
        if not _point_in_rings(point, rings):
            misplaced.append(f"{site['name']} ({site['region']}) -> {point}")
    assert not misplaced, "sites projected outside their region: " + "; ".join(misplaced)


def test_every_seeded_site_lands_inside_the_map_viewbox():
    min_x, min_y, width, height = MAP_VIEWBOX
    for site in SITES:
        x, y = project(site["latitude"], site["longitude"])
        assert min_x <= x <= min_x + width, site["name"]
        assert min_y <= y <= min_y + height, site["name"]


def test_seed_covers_every_tracked_region_and_carries_coordinates():
    from app.regions import REGIONS

    assert {s["region"] for s in SITES} == set(REGIONS)
    for site in SITES:
        assert -90 < site["latitude"] < 90
        assert -180 <= site["longitude"] <= 180
        assert math.isfinite(site["capacity_mw"]) and site["capacity_mw"] > 0
