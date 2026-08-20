"""Geographic projection for the Italy map — pure, no database, no I/O.

Turns a site's real latitude/longitude into a point in the coordinate space of
`app/templates/_italy_map.html`, so a facility can be drawn where it actually
is rather than somewhere inside a region-coloured blob.

WHERE THE CONSTANTS COME FROM (they are not magic numbers)
----------------------------------------------------------
The map SVG is third-party artwork (MapSVG's Italy, via the @svg-maps/italy
npm package) drawn in an arbitrary 610x793 coordinate box. Nothing in it
declares a projection, so the projection was *measured*:
`scripts/calibrate_map_projection.py` fits every one of the 20 region polygons
in that SVG against the real Italian regional boundaries and reports the
residual error. Run it to re-derive these numbers at any time.

The answer is that the map is a plain **Mercator** projection, unrotated:
fitting a 6-parameter affine transform improves on this 2-parameter linear one
by nothing, while an equirectangular model is about 20x worse. Residual error
across all 20 regions is at most 0.7 km (mean 0.3 km), against a map scale of
roughly 1.9 km per SVG unit — i.e. under half a unit, which is invisible at
every zoom level the UI offers.

WHY THIS LIVES ONLY ON THE SERVER
---------------------------------
`GET /api/facilities` sends each facility's precomputed `map_x`/`map_y`, and
static/app.js just draws them. The front end deliberately does NOT re-implement
this formula: unlike `t()` — where a small mirrored helper buys a genuinely
client-rendered UI — a second copy of calibrated constants buys nothing and can
drift silently, which is the exact failure mode this project has already been
bitten by once (see ws.py's facility_payload docstring).

IF THE MAP IS EVER REPLACED
---------------------------
Re-run the calibration script against the new SVG and paste the new constants
here. `tests/test_geo.py` checks every seeded site still lands inside its own
region's polygon in the actual template, so a mismatch fails a test rather than
quietly scattering markers into the sea.
"""

import math

# The viewBox of the SVG these constants target: (min_x, min_y, width, height).
# Kept here so callers can bounds-check a projected point without re-reading
# the template. Must match the viewBox attribute in _italy_map.html.
MAP_VIEWBOX = (0.0, 0.0, 610.0, 793.0)

# x is linear in longitude; Mercator never distorts the longitude axis.
_X_SCALE = 51.2746154157
_X_OFFSET = -339.4416324400

# y is linear in the Mercator latitude term below.
_Y_SCALE = 51.0768732542
_Y_OFFSET = 2733.7012978022


def mercator_y(latitude: float) -> float:
    """The Mercator vertical coordinate, in degree-equivalent units.

    Negated so it grows *downward* like an SVG y axis does: further north is a
    smaller number. Undefined at the poles, where the tangent diverges — hence
    the guard in project().
    """
    return -math.degrees(math.log(math.tan(math.pi / 4 + math.radians(latitude) / 2)))


def project(latitude: float, longitude: float) -> tuple[float, float]:
    """Project WGS84 degrees onto the map's coordinate space.

    Returns (x, y) in SVG units. Raises ValueError on input that has no
    meaningful position — non-finite values, or a latitude at/beyond a pole
    where the Mercator term is infinite. Raising rather than clamping is
    deliberate: a site with broken coordinates should surface as an error at
    the point of use, not as a marker silently parked at the edge of the map.
    """
    if not (math.isfinite(latitude) and math.isfinite(longitude)):
        raise ValueError("latitude and longitude must be finite numbers")
    if not -90.0 < latitude < 90.0:
        raise ValueError("latitude must be strictly between -90 and 90 degrees")

    x = _X_SCALE * longitude + _X_OFFSET
    y = _Y_SCALE * mercator_y(latitude) + _Y_OFFSET
    return x, y


def is_on_map(x: float, y: float) -> bool:
    """Whether a projected point falls inside the map's viewBox."""
    min_x, min_y, width, height = MAP_VIEWBOX
    return min_x <= x <= min_x + width and min_y <= y <= min_y + height
