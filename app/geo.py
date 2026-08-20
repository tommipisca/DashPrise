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

WHERE THE PROJECTION RUNS
-------------------------
Drawing is server-side: `GET /api/facilities` sends each facility's
precomputed `map_x`/`map_y` and static/app.js just plots them. The front end
deliberately does NOT re-implement this formula — a second copy of calibrated
constants in another language buys nothing and can drift silently, the exact
failure mode this project has already been bitten by once (see ws.py's
facility_payload docstring).

The one exception is the site-registry form, where a manager places a site by
clicking the map and the coordinates have to appear as they click. Even there
the constants are declared only here: `PROJECTION_CONSTANTS` is handed to the
template and embedded as data, so the browser applies numbers it was *given*
rather than keeping its own copy of them. One source of truth, two consumers.

IF THE MAP IS EVER REPLACED
---------------------------
Re-run the calibration script against the new SVG and paste the new constants
here. `tests/test_geo.py` checks every seeded site still lands inside its own
region's polygon in the actual template, so a mismatch fails a test rather than
quietly scattering markers into the sea.
"""

import math
import re
from pathlib import Path
from typing import Optional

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


# ---------------------------------------------------------------------------
# The inverse projection, and the constants the browser needs
# ---------------------------------------------------------------------------
#
# The site-registry form lets a manager place a site by clicking the map, which
# means turning a point in SVG space back into coordinates — on the client, as
# it happens, because a server round trip per click would be absurd.
#
# The constants are still declared in exactly one place: this module hands them
# to the template (see PROJECTION_CONSTANTS), which embeds them as data. The
# browser applies numbers it was given rather than carrying its own copy of the
# formula's magic values, so there is still nothing to drift.


def inverse_mercator_y(y_degrees: float) -> float:
    """Inverse of mercator_y(): the latitude whose Mercator term is y."""
    return math.degrees(2 * math.atan(math.exp(math.radians(-y_degrees))) - math.pi / 2)


def unproject(x: float, y: float) -> tuple[float, float]:
    """Turn a point in the map's coordinate space back into (latitude, longitude)."""
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError("x and y must be finite numbers")
    longitude = (x - _X_OFFSET) / _X_SCALE
    latitude = inverse_mercator_y((y - _Y_OFFSET) / _Y_SCALE)
    return latitude, longitude


# Handed to the registry form as JSON. Keys are deliberately plain data, not a
# serialised function: the client re-implements two multiplications, not the
# calibration.
PROJECTION_CONSTANTS = {
    "x_scale": _X_SCALE,
    "x_offset": _X_OFFSET,
    "y_scale": _Y_SCALE,
    "y_offset": _Y_OFFSET,
    "viewbox": list(MAP_VIEWBOX),
}


# ---------------------------------------------------------------------------
# Region geometry, read back out of the map itself
# ---------------------------------------------------------------------------
#
# The registry needs to answer "is this point actually in Piemonte?" so a site
# can't claim a region its coordinates contradict — the site-level twin of the
# devices module's "the device must be inside its room" check.
#
# The polygons are read from app/templates/_italy_map.html rather than from a
# separate data file, on purpose: the map IS the authority here. If a point
# passes this check it will visibly land inside that region's shape, because
# the check and the drawing use the same path data.

_MAP_TEMPLATE = Path(__file__).resolve().parent / "templates" / "_italy_map.html"

# Parsed once, on first use. The file is static and the parse is a few
# milliseconds, but there is no reason to redo it per request.
_REGION_POLYGONS: Optional[dict[str, list[list[tuple[float, float]]]]] = None


def _parse_region_paths(html: str):
    """Yield (region name, path data) for the tracked regions in the map.

    The lookbehind is load-bearing: a naive `d="..."` search also matches the
    tail of `aria-pressed="false"` and hands back a five-character path, which
    silently produces a plausible but completely wrong shape.
    """
    for tag in re.finditer(r"<path\b([^>]*)>", html, re.S):
        attrs = tag.group(1)
        region = re.search(r'data-region="([^"]+)"', attrs)
        if region is None:
            continue  # one of the 14 untracked regions, drawn for context only
        d = re.search(r'(?<![A-Za-z-])d="([^"]+)"', attrs, re.S)
        if d is not None:
            yield region.group(1), d.group(1)


def _rings(path_data: str) -> list[list[tuple[float, float]]]:
    """Absolute point rings for a path built only from 'm' and 'z' commands.

    A lowercase 'm' moveto is relative to the CURRENT POINT, so the running
    position carries across subpaths instead of resetting. Getting this wrong
    throws every region with islands (Toscana with Elba, Lazio with Ponza)
    hundreds of kilometres off, while still producing a shape that looks
    superficially reasonable.
    """
    rings = []
    x = y = 0.0
    for chunk in re.split(r"[mM]", path_data):
        chunk = chunk.strip().rstrip("zZ").strip()
        if not chunk:
            continue
        numbers = [float(n) for n in re.findall(r"-?\d*\.?\d+(?:e-?\d+)?", chunk)]
        points = []
        for i in range(0, len(numbers) - 1, 2):
            x += numbers[i]
            y += numbers[i + 1]
            points.append((x, y))
        if len(points) >= 3:
            rings.append(points)
    return rings


def region_polygons() -> dict[str, list[list[tuple[float, float]]]]:
    """The tracked regions' outlines, in map coordinates, keyed by region name."""
    global _REGION_POLYGONS
    if _REGION_POLYGONS is None:
        html = _MAP_TEMPLATE.read_text(encoding="utf-8")
        _REGION_POLYGONS = {
            region: _rings(path_data)
            for region, path_data in _parse_region_paths(html)
        }
    return _REGION_POLYGONS


def _point_in_rings(point, rings) -> bool:
    """Even-odd ray casting across every ring of a shape (islands included)."""
    px, py = point
    crossings = 0
    for ring in rings:
        for i, (x0, y0) in enumerate(ring):
            x1, y1 = ring[(i + 1) % len(ring)]
            if (y0 > py) != (y1 > py):
                if x0 + (py - y0) / (y1 - y0) * (x1 - x0) > px:
                    crossings += 1
    return crossings % 2 == 1


def region_containing(latitude: float, longitude: float) -> Optional[str]:
    """Which tracked region these coordinates fall in, or None.

    None covers both "somewhere else in Italy" and "not in Italy at all" — the
    registry treats them the same way, as "not one of the regions we track".
    """
    try:
        point = project(latitude, longitude)
    except ValueError:
        return None
    for region, rings in region_polygons().items():
        if _point_in_rings(point, rings):
            return region
    return None
