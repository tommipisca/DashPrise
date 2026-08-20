"""Validation for the manager's site-registry form — pure, no database.

Same shape and the same convention as app/leave.py and app/devices.py: parse
and check the raw strings a form submits, and return **catalog keys** rather
than sentences, so the caller renders them in the user's language.

Why the registry is the manager's and not the admin's is recorded in
docs/superpowers/specs/2026-08-20-site-registry-and-geographic-map-design.md;
the short version is that a site's status comes from an external authoritative
system, but *which contract we took on, for whom, and where* is a business
decision no API produces.
"""

from datetime import date
from typing import Optional

from .geo import region_containing
from .models import PlantType
from .regions import REGIONS

# Everything optional in the model is optional here too. A site can be
# registered before anyone knows its client or its commissioning date; only
# the fields the map and the list genuinely need are required.
REQUIRED = ("name", "region", "latitude", "longitude")


def _clean(value) -> str:
    return (value or "").strip()


def _to_float(raw) -> Optional[float]:
    """Parse a number the way a person types it, or None if it isn't one.

    Accepts a comma as the decimal separator: the UI is available in Italian,
    where 43,5485 is the natural way to write it, and rejecting that would be
    a needless papercut.
    """
    text = _clean(raw).replace(",", ".")
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value == value and abs(value) != float("inf") else None


def validate_site_fields(
    *,
    name,
    region,
    latitude,
    longitude,
    plant_type="",
    capacity_mw="",
    commissioned_on="",
    address="",
    municipality="",
    province="",
    client="",
    contact_name="",
    contact_phone="",
    notes="",
) -> tuple[list[str], dict]:
    """Check a submitted site and return (error keys, parsed values).

    Every independent problem is reported in one pass — the form re-renders
    with the list, and discovering the mistakes one save at a time would be a
    miserable way to fill in a dozen fields.
    """
    errors: list[str] = []

    clean_name = _clean(name)
    if not clean_name:
        errors.append("sites.error_name")

    clean_region = _clean(region)
    if clean_region not in REGIONS:
        # Not "is this a real Italian region" but "is this one of the six the
        # map can draw" — a site anywhere else would have no shape to sit in
        # and would be unreachable through the UI.
        errors.append("sites.error_region")

    lat = _to_float(latitude)
    lon = _to_float(longitude)
    if lat is None or lon is None or not (-90 < lat < 90) or not (-180 <= lon <= 180):
        errors.append("sites.error_coordinates")
    elif clean_region in REGIONS and region_containing(lat, lon) != clean_region:
        # Deliberately only checked once the coordinates parse and the region
        # is real: reporting "outside the region" for input we couldn't read
        # would be both confusing and untrue. One complaint per problem.
        errors.append("sites.error_outside_region")

    parsed_type = None
    if _clean(plant_type):
        try:
            parsed_type = PlantType(_clean(plant_type))
        except ValueError:
            errors.append("sites.error_plant_type")

    capacity = None
    if _clean(capacity_mw):
        capacity = _to_float(capacity_mw)
        if capacity is None or capacity <= 0:
            errors.append("sites.error_capacity")
            capacity = None

    commissioned = None
    if _clean(commissioned_on):
        try:
            commissioned = date.fromisoformat(_clean(commissioned_on))
        except ValueError:
            errors.append("sites.error_date")

    values = {
        "name": clean_name,
        "region": clean_region,
        "latitude": lat,
        "longitude": lon,
        "plant_type": parsed_type,
        "capacity_mw": capacity,
        "commissioned_on": commissioned,
        "address": _clean(address) or None,
        "municipality": _clean(municipality) or None,
        "province": _clean(province).upper() or None,
        "client": _clean(client) or None,
        "contact_name": _clean(contact_name) or None,
        "contact_phone": _clean(contact_phone) or None,
        "notes": _clean(notes) or None,
    }
    return errors, values
