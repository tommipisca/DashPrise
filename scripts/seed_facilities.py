"""Development-only helper: creates the simulated sites DashPrise monitors,
complete with their registry (address, coordinates, plant details, contact).

Deliberately a small, fixed set — two sites in each of the six tracked regions
— rather than something huge or randomly generated: enough to make the map and
the live updates feel real without turning manual testing into a chore.

WHAT IS REAL HERE AND WHAT IS NOT
---------------------------------
The **localities and their coordinates are real**, on purpose: it means the
markers on the map can be checked against an atlas, and a bug in the
projection shows up as "Livorno is in the sea" rather than as a plausible
blob. Everything else — plant names, capacities, clients, contact people and
phone numbers — is **invented**, and no plant, company or person named below
is meant to correspond to a real one. That split matches the project's
standing position: the site feed is a stand-in for the company's real status
API (see app/models.py and the README's "A note on scope").

UPGRADING AN EXISTING DATABASE
------------------------------
Earlier versions of this script created sites with generated names like
"Piemonte — Site 1". Each entry below records the name it replaces, so a
database seeded before the registry existed is **updated in place** rather
than gaining a second set of twelve sites beside the old ones. Updating in
place also preserves each facility's id — and with it its whole Problem
history, which soft-references that id.

Usage (with the venv activated, from the project root):
    python scripts/seed_facilities.py

Safe to run more than once: a site that already carries its registry is left
alone.
"""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session, select

from app.database import engine, init_db
from app.models import Facility, FacilityStatus, PlantType

# Two facilities per region keeps the total at a dozen: enough variety to make
# the map and list interesting, not so many that manual testing (or a live
# demo) gets hard to follow.
FACILITIES_PER_REGION = 2

# The registry. `legacy_name` is the generated name this entry replaces in a
# database seeded before the registry existed — see the module docstring.
#
# tests/test_geo.py projects every one of these and asserts it lands inside
# its own region's polygon in _italy_map.html, so a typo'd coordinate fails a
# test instead of quietly putting a marker in the Adriatic.
SITES = [
    {
        "name": "Centrale Moncalieri Nord",
        "legacy_name": "Piemonte — Site 1",
        "region": "Piemonte",
        "address": "Strada Carignano 42",
        "municipality": "Moncalieri",
        "province": "TO",
        "latitude": 45.0003,
        "longitude": 7.6811,
        "plant_type": PlantType.COGENERATION,
        "capacity_mw": 141.0,
        "commissioned_on": date(2009, 6, 15),
        "client": "Nordovest Energia S.p.A.",
        "contact_name": "Marco Gallo",
        "contact_phone": "+39 011 555 0142",
        "notes": "Accesso mezzi pesanti solo dal cancello est. Turbina 2 in revisione programmata ogni marzo.",
    },
    {
        "name": "Impianto Villadossola",
        "legacy_name": "Piemonte — Site 2",
        "region": "Piemonte",
        "address": "Via Boldrini 8",
        "municipality": "Villadossola",
        "province": "VB",
        "latitude": 46.0672,
        "longitude": 8.2661,
        "plant_type": PlantType.HYDROELECTRIC,
        "capacity_mw": 38.5,
        "commissioned_on": date(1998, 4, 2),
        "client": "Consorzio Idrico Ossolano",
        "contact_name": "Silvia Ferraris",
        "contact_phone": "+39 0324 555 0118",
        "notes": "Strada di accesso soggetta a chiusura per neve da dicembre a marzo.",
    },
    {
        "name": "Centrale Cassano d'Adda",
        "legacy_name": "Lombardia — Site 1",
        "region": "Lombardia",
        "address": "Via Milano 217",
        "municipality": "Cassano d'Adda",
        "province": "MI",
        "latitude": 45.5279,
        "longitude": 9.5153,
        "plant_type": PlantType.COMBINED_CYCLE,
        "capacity_mw": 385.0,
        "commissioned_on": date(2012, 9, 30),
        "client": "Val Padana Utilities S.r.l.",
        "contact_name": "Andrea Bonomi",
        "contact_phone": "+39 0363 555 0177",
        "notes": "Sala controllo presidiata 24/7. Badge temporanei da richiedere il giorno prima.",
    },
    {
        "name": "Cogeneratore Sesto",
        "legacy_name": "Lombardia — Site 2",
        "region": "Lombardia",
        "address": "Viale Edison 5",
        "municipality": "Sesto San Giovanni",
        "province": "MI",
        "latitude": 45.5333,
        "longitude": 9.2333,
        "plant_type": PlantType.COGENERATION,
        "capacity_mw": 62.0,
        "commissioned_on": date(2016, 2, 8),
        "client": "Teleriscaldamento Sesto S.p.A.",
        "contact_name": "Chiara Meneghin",
        "contact_phone": "+39 02 555 0163",
        "notes": "Impianto in area urbana: limiti di rumore stringenti nelle ore notturne.",
    },
    {
        "name": "Centrale Piacenza Ovest",
        "legacy_name": "Emilia-Romagna — Site 1",
        "region": "Emilia-Romagna",
        "address": "Località Borgoforte 3",
        "municipality": "Piacenza",
        "province": "PC",
        "latitude": 45.0526,
        "longitude": 9.6930,
        "plant_type": PlantType.COMBINED_CYCLE,
        "capacity_mw": 410.0,
        "commissioned_on": date(2011, 11, 21),
        "client": "Emiliana Generazione S.p.A.",
        "contact_name": "Paolo Ranieri",
        "contact_phone": "+39 0523 555 0129",
        "notes": "Prelievo acqua di raffreddamento dal Po: portata monitorata dal consorzio di bonifica.",
    },
    {
        "name": "Cogeneratore Ferrara Sud",
        "legacy_name": "Emilia-Romagna — Site 2",
        "region": "Emilia-Romagna",
        "address": "Via Marconi 96",
        "municipality": "Ferrara",
        "province": "FE",
        "latitude": 44.8378,
        "longitude": 11.6197,
        "plant_type": PlantType.COGENERATION,
        "capacity_mw": 78.0,
        "commissioned_on": date(2014, 7, 4),
        "client": "Emiliana Generazione S.p.A.",
        "contact_name": "Giulia Bertolini",
        "contact_phone": "+39 0532 555 0155",
        "notes": "Fermata annuale concordata in agosto con il polo chimico servito dal vapore.",
    },
    {
        "name": "Centrale Livorno Porto",
        "legacy_name": "Toscana — Site 1",
        "region": "Toscana",
        "address": "Calata Orlando 12",
        "municipality": "Livorno",
        "province": "LI",
        "latitude": 43.5485,
        "longitude": 10.3106,
        "plant_type": PlantType.COMBINED_CYCLE,
        "capacity_mw": 296.0,
        "commissioned_on": date(2007, 3, 12),
        "client": "Litorale Energia S.p.A.",
        "contact_name": "Davide Corsi",
        "contact_phone": "+39 0586 555 0134",
        "notes": "Area portuale: ingresso subordinato all'autorizzazione dell'autorità di sistema portuale.",
    },
    {
        "name": "Impianto Larderello 4",
        "legacy_name": "Toscana — Site 2",
        "region": "Toscana",
        "address": "Via del Vapore 1",
        "municipality": "Larderello",
        "province": "PI",
        "latitude": 43.2333,
        "longitude": 10.8667,
        "plant_type": PlantType.GEOTHERMAL,
        "capacity_mw": 20.0,
        "commissioned_on": date(2003, 10, 27),
        "client": "Toscana Vapore S.r.l.",
        "contact_name": "Elena Nardi",
        "contact_phone": "+39 0588 555 0146",
        "notes": "Monitoraggio continuo dell'idrogeno solforato; DPI obbligatori in area pozzi.",
    },
    {
        "name": "Centrale Civitavecchia Nord",
        "legacy_name": "Lazio — Site 1",
        "region": "Lazio",
        "address": "Località Fiumaretta 7",
        "municipality": "Civitavecchia",
        "province": "RM",
        "latitude": 42.0938,
        "longitude": 11.7961,
        "plant_type": PlantType.GAS_TURBINE,
        "capacity_mw": 168.0,
        "commissioned_on": date(2010, 5, 19),
        "client": "Litorale Energia S.p.A.",
        "contact_name": "Roberto Salvi",
        "contact_phone": "+39 0766 555 0171",
        "notes": "Due turbine a gas in configurazione peaking: avviamenti frequenti, usura monitorata.",
    },
    {
        "name": "Cogeneratore Aprilia",
        "legacy_name": "Lazio — Site 2",
        "region": "Lazio",
        "address": "Via delle Industrie 44",
        "municipality": "Aprilia",
        "province": "LT",
        "latitude": 41.5947,
        "longitude": 12.6547,
        "plant_type": PlantType.COGENERATION,
        "capacity_mw": 54.0,
        "commissioned_on": date(2018, 1, 23),
        "client": "Agro Pontino Servizi S.p.A.",
        "contact_name": "Martina De Luca",
        "contact_phone": "+39 06 555 0188",
        "notes": "Serve il distretto industriale: fermate da concordare con almeno 15 giorni di preavviso.",
    },
    {
        "name": "Centrale Brindisi Est",
        "legacy_name": "Puglia — Site 1",
        "region": "Puglia",
        "address": "Contrada Giancola 21",
        "municipality": "Brindisi",
        "province": "BR",
        "latitude": 40.6327,
        "longitude": 17.9418,
        "plant_type": PlantType.GAS_TURBINE,
        "capacity_mw": 212.0,
        "commissioned_on": date(2013, 8, 6),
        "client": "Adriatica Impianti S.p.A.",
        "contact_name": "Vito Palmisano",
        "contact_phone": "+39 0831 555 0192",
        "notes": "Vento costante da nord-ovest: verificare l'ancoraggio dei ponteggi prima dei lavori in quota.",
    },
    {
        "name": "Cogeneratore Taranto",
        "legacy_name": "Puglia — Site 2",
        "region": "Puglia",
        "address": "Strada Statale 7 km 12",
        "municipality": "Taranto",
        "province": "TA",
        "latitude": 40.4644,
        "longitude": 17.2470,
        "plant_type": PlantType.COGENERATION,
        "capacity_mw": 96.0,
        "commissioned_on": date(2015, 12, 3),
        "client": "Adriatica Impianti S.p.A.",
        "contact_name": "Anna Lorusso",
        "contact_phone": "+39 099 555 0107",
        "notes": "Vapore ceduto a utenza industriale continua: nessuna fermata non programmata ammessa.",
    },
]

# The registry fields the seed writes. Kept as one list so "create" and
# "upgrade an existing row" can't drift apart on which fields they cover.
_REGISTRY_FIELDS = (
    "name",
    "region",
    "address",
    "municipality",
    "province",
    "latitude",
    "longitude",
    "plant_type",
    "capacity_mw",
    "commissioned_on",
    "client",
    "contact_name",
    "contact_phone",
    "notes",
)


def _apply(facility: Facility, site: dict) -> None:
    for field in _REGISTRY_FIELDS:
        setattr(facility, field, site[field])


def main() -> None:
    init_db()

    with Session(engine) as session:
        created = updated = 0
        for site in SITES:
            existing = session.exec(
                select(Facility).where(Facility.name == site["name"])
            ).first()

            if existing is None:
                # Fall back to the generated name this entry replaces, so a
                # database seeded before the registry existed is upgraded in
                # place — keeping its id, and its problem history with it.
                existing = session.exec(
                    select(Facility).where(Facility.name == site["legacy_name"])
                ).first()
                if existing is not None:
                    _apply(existing, site)
                    session.add(existing)
                    updated += 1
                    continue

                session.add(
                    Facility(status=FacilityStatus.HEALTHY, **{f: site[f] for f in _REGISTRY_FIELDS})
                )
                created += 1
                continue

            # Already present under its real name: only fill it in if the
            # registry is still empty, so a hand-edited row isn't clobbered.
            if existing.latitude is None:
                _apply(existing, site)
                session.add(existing)
                updated += 1

        session.commit()

        print(f"Created {created} facilit{'y' if created == 1 else 'ies'}.")
        print(f"Updated {updated} existing facilit{'y' if updated == 1 else 'ies'} with registry data.")
        if created == 0 and updated == 0:
            print("(Everything was already up to date — nothing to do.)")


if __name__ == "__main__":
    main()
