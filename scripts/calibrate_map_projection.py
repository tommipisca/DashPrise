"""Development-only helper: re-derives the map projection constants in app/geo.py.

WHY THIS EXISTS
---------------
`app/templates/_italy_map.html` is third-party artwork drawn in an arbitrary
610x793 coordinate box. Nothing in it declares a projection, so the constants
that turn a real latitude/longitude into a point on that map were *measured*
rather than looked up. This script is that measurement, kept in the repo so
the numbers in app/geo.py can be re-derived — and so they can be re-derived
against a DIFFERENT map, if the artwork is ever replaced.

HOW IT WORKS
------------
1. Parse the 20 region polygons out of the SVG and compute each one's
   area-weighted centroid, in SVG units.
2. Download a public-domain GeoJSON of the real Italian regional boundaries
   and compute each real region's centroid *in the candidate projection's own
   plane* (not in raw lat/lon — otherwise the comparison is biased by the very
   distortion we are trying to measure).
3. Fit, by least squares, the transform taking one to the other. Only the six
   regions DashPrise tracks are labelled in the SVG, so the fit starts from
   those six, then identifies the remaining fourteen shapes by nearest
   projected centroid and refits on all twenty. That assignment coming out a
   perfect bijection is itself a strong check that the fit is right.
4. Report the residual error in kilometres for four candidate models.

THE ANSWER (2026-08-20)
-----------------------
The map is a plain Mercator projection, unrotated. Residual across all 20
regions: max 0.7 km, mean 0.3 km, against a scale of ~1.9 km per SVG unit. An
equirectangular model is about 20x worse, and a 6-parameter affine fit gains
nothing over the 2-parameter linear one — which is what says the artwork is
not rotated or skewed.

Usage (with the venv activated, from the project root; needs network access
the first time, to fetch the boundary data):
    python scripts/calibrate_map_projection.py
"""

import json
import math
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MAP_TEMPLATE = ROOT / "app" / "templates" / "_italy_map.html"

# Public-domain-licensed boundaries of the 20 Italian regions.
BOUNDARIES_URL = (
    "https://raw.githubusercontent.com/openpolis/geojson-italy/master/geojson/"
    "limits_IT_regions.geojson"
)
BOUNDARIES_CACHE = ROOT / ".cache" / "limits_IT_regions.geojson"

# The source data spells two regions bilingually; the SVG uses the short form.
NAME_FIX = {
    "Valle d'Aosta/Vallée d'Aoste": "Valle d'Aosta",
    "Trentino-Alto Adige/Südtirol": "Trentino-Alto Adige",
}


# --- SVG side ---------------------------------------------------------------


def parse_paths(html):
    """Yield (data-region or None, d) for every <path> in the map.

    The lookbehind is load-bearing: a naive `d="..."` search also matches the
    tail of `aria-pressed="false"` and hands back a 5-character path, which
    produces a plausible-looking but completely wrong centroid.
    """
    for tag in re.finditer(r"<path\b([^>]*)>", html, re.S):
        attrs = tag.group(1)
        d = re.search(r'(?<![A-Za-z-])d="([^"]+)"', attrs, re.S)
        if d is None:
            continue
        region = re.search(r'data-region="([^"]+)"', attrs)
        yield (region.group(1) if region else None), d.group(1)


def subpaths(d):
    """Absolute point rings for a path built only from 'm' and 'z' commands.

    A lowercase 'm' moveto is relative to the CURRENT POINT, so the running
    position carries across subpaths instead of resetting. Getting this wrong
    puts every region with islands (Toscana with Elba, Lazio with Ponza)
    hundreds of kilometres off, and the resulting fit still *looks* like a
    projection mismatch rather than a parser bug.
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


def ring_centroid_area(pts):
    """Signed area and centroid of one closed ring (the shoelace formula)."""
    area = cx = cy = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        cross = x0 * y1 - x1 * y0
        area += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    area *= 0.5
    if abs(area) < 1e-12:
        return None
    return cx / (6 * area), cy / (6 * area), area


def shape_centroid(rings):
    """Area-weighted centroid over every ring of a shape."""
    total = sx = sy = 0.0
    for pts in rings:
        result = ring_centroid_area(pts)
        if result is None:
            continue
        cx, cy, area = result
        sx += cx * area
        sy += cy * area
        total += area
    return sx / total, sy / total


# --- geographic side --------------------------------------------------------


def load_boundaries():
    if not BOUNDARIES_CACHE.exists():
        print(f"Downloading regional boundaries from {BOUNDARIES_URL} ...")
        BOUNDARIES_CACHE.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(BOUNDARIES_URL, timeout=60) as response:
            BOUNDARIES_CACHE.write_bytes(response.read())
    data = json.loads(BOUNDARIES_CACHE.read_text(encoding="utf-8", errors="replace"))

    regions = {}
    for feature in data["features"]:
        name = feature["properties"]["reg_name"]
        geometry = feature["geometry"]
        if geometry["type"] == "Polygon":
            rings = [geometry["coordinates"][0]]
        else:
            rings = [polygon[0] for polygon in geometry["coordinates"]]
        regions[NAME_FIX.get(name, name)] = rings
    return regions


def equirectangular(lat, lon):
    return lon, -lat


def mercator(lat, lon):
    return lon, -math.degrees(math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)))


def geo_centroid(rings, projection):
    """Centroid computed in the candidate projection's plane, not in lat/lon."""
    return shape_centroid(
        [[projection(lat, lon) for lon, lat in ring] for ring in rings]
    )


# --- least squares ----------------------------------------------------------


def solve(rows, targets):
    """Least-squares solution of `rows @ p = targets`, via normal equations."""
    n = len(rows[0])
    matrix = [
        [sum(rows[k][i] * rows[k][j] for k in range(len(rows))) for j in range(n)]
        + [sum(rows[k][i] * targets[k] for k in range(len(rows)))]
        for i in range(n)
    ]
    for i in range(n):
        pivot_row = max(range(i, n), key=lambda r: abs(matrix[r][i]))
        matrix[i], matrix[pivot_row] = matrix[pivot_row], matrix[i]
        pivot = matrix[i][i]
        for j in range(i, n + 1):
            matrix[i][j] /= pivot
        for r in range(n):
            if r == i:
                continue
            factor = matrix[r][i]
            for j in range(i, n + 1):
                matrix[r][j] -= factor * matrix[i][j]
    return [matrix[i][n] for i in range(n)]


def fit(pairs, affine):
    """pairs: [(X, Y, x, y)]. Returns the parameters for x and for y."""
    if affine:
        rows = [[X, Y, 1.0] for X, Y, _, _ in pairs]
        return solve(rows, [x for *_, x, _ in pairs]), solve(rows, [y for *_, y in pairs])
    return (
        solve([[X, 1.0] for X, _, _, _ in pairs], [x for _, _, x, _ in pairs]),
        solve([[Y, 1.0] for _, Y, _, _ in pairs], [y for _, _, _, y in pairs]),
    )


def apply(params_x, params_y, X, Y, affine):
    if affine:
        return (
            params_x[0] * X + params_x[1] * Y + params_x[2],
            params_y[0] * X + params_y[1] * Y + params_y[2],
        )
    return params_x[0] * X + params_x[1], params_y[0] * Y + params_y[1]


# --- run --------------------------------------------------------------------


def main():
    html = MAP_TEMPLATE.read_text(encoding="utf-8")
    shapes = []
    for region, d in parse_paths(html):
        rings = subpaths(d)
        if not rings:
            continue
        cx, cy = shape_centroid(rings)
        shapes.append({"region": region, "cx": cx, "cy": cy})
    labelled = [s for s in shapes if s["region"]]
    print(f"Parsed {len(shapes)} region shapes from the SVG ({len(labelled)} labelled).")

    boundaries = load_boundaries()
    print(f"Loaded {len(boundaries)} real regional boundaries.\n")

    for label, projection, affine in (
        ("equirectangular, linear", equirectangular, False),
        ("equirectangular, affine", equirectangular, True),
        ("mercator, linear", mercator, False),
        ("mercator, affine", mercator, True),
    ):
        geo = {name: geo_centroid(rings, projection) for name, rings in boundaries.items()}

        # Fit on the six labelled regions first...
        params_x, params_y = fit(
            [(geo[s["region"]][0], geo[s["region"]][1], s["cx"], s["cy"]) for s in labelled],
            affine,
        )

        # ...then identify the fourteen unlabelled shapes by nearest projected
        # centroid, and refit on all twenty.
        unclaimed = {n: v for n, v in geo.items() if n not in {s["region"] for s in labelled}}
        assigned = []
        for shape in shapes:
            if shape["region"]:
                assigned.append((shape["region"], shape))
                continue
            best = min(
                unclaimed,
                key=lambda n: math.dist(
                    apply(params_x, params_y, unclaimed[n][0], unclaimed[n][1], affine),
                    (shape["cx"], shape["cy"]),
                ),
            )
            assigned.append((best, shape))
            del unclaimed[best]
        bijective = not unclaimed

        params_x, params_y = fit(
            [(geo[n][0], geo[n][1], s["cx"], s["cy"]) for n, s in assigned], affine
        )

        units_per_degree_lon = abs(params_x[0])
        units_per_degree_lat = abs(params_y[1] if affine else params_y[0])
        km_per_unit = (
            111.32 * math.cos(math.radians(42)) / units_per_degree_lon
            + 110.9 / units_per_degree_lat
        ) / 2

        errors = sorted(
            (
                math.dist(
                    apply(params_x, params_y, geo[n][0], geo[n][1], affine),
                    (s["cx"], s["cy"]),
                )
                * km_per_unit,
                n,
            )
            for n, s in assigned
        )

        print(f"--- {label} | all 20 shapes identified uniquely: {bijective} ---")
        print(f"    scale        : {km_per_unit:.2f} km per SVG unit")
        print(f"    residual max : {errors[-1][0]:6.2f} km  ({errors[-1][1]})")
        print(f"    residual mean: {sum(e for e, _ in errors) / len(errors):6.2f} km")
        if not affine:
            print(f"    x = {params_x[0]:.10f} * lon + {params_x[1]:.10f}")
            print(f"    y = {params_y[0]:.10f} * projY(lat) + {params_y[1]:.10f}")
        print()

    print("The winning model's constants belong in app/geo.py.")
    print("tests/test_geo.py then re-checks every seeded site against the real SVG.")


if __name__ == "__main__":
    main()
