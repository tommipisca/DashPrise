"""Single source of truth for the ordered list of (simulated) regions.

Shared between scripts/seed_facilities.py (which creates the facilities)
and the dashboard route (which renders the region map in this same
order) so the two can't drift apart. Roughly north-to-south — used only
to position the region tiles top-to-bottom in the stylized map, not
meant as accurate geography (see the seed script for more on that).
"""

REGIONS = [
    "Piemonte",
    "Lombardia",
    "Emilia-Romagna",
    "Toscana",
    "Lazio",
    "Puglia",
]
