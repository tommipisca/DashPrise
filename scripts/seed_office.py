"""Development-only helper: seeds the company office — rooms, devices, the
connection details for each, and their consumables.

The layout is a plausible small industrial-plant company's premises rather
than a real floor plan: Tommaso chose not to block the devices module on
getting a real one (see
docs/superpowers/specs/2026-08-20-devices-module-design.md). Because the
geometry is data rather than a modelled asset, swapping in the real plan later
means editing rows here, not rewriting the renderer.

Metres throughout. Origin at the building's south-west corner; x runs east, z
runs north, y is up (Three.js convention — see app/devices.py). Floor 0 is the
ground floor, floor 1 the offices above.

Usage (with the venv activated, from the project root):
    python scripts/seed_office.py

Safe to run more than once: if any room already exists the script does
nothing rather than duplicating the office.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session, select  # noqa: E402

from app.database import engine, init_db  # noqa: E402
from app.models import (  # noqa: E402
    Device,
    DeviceAccess,
    DeviceEndpoint,
    DeviceKind,
    DeviceSupply,
    Role,
    Room,
)

# name, floor, x, z, width, depth, height
ROOMS = [
    ("Reception",        0,  0.0,  0.0,  6.0, 5.0, 3.0),
    ("Sala riunioni",    0,  6.0,  0.0,  7.0, 5.0, 3.0),
    ("Officina",         0, 13.0,  0.0, 10.0, 9.0, 5.5),
    ("Magazzino",        0,  0.0,  5.0,  6.0, 4.0, 3.0),
    ("Ufficio tecnico",  1,  0.0,  0.0,  9.0, 6.0, 3.0),
    ("Uffici",           1,  9.0,  0.0,  8.0, 6.0, 3.0),
    ("Sala server",      1, 17.0,  0.0,  3.0, 3.0, 3.0),
]

# room, name, kind, model, x, z, mount, endpoints, supplies, access roles
# Positions are relative to the room's own corner, so they must stay inside
# (0..width, 0..depth) — the same rule validate_device_fields() enforces for
# the admin form.
DEVICES = [
    ("Reception", "Multifunzione ingresso", DeviceKind.MFP,
     "Canon iR-ADV C3826i", 4.5, 1.0, "floor",
     [("Percorso di rete", r"\\PRISE-SRV\MFP-REC-01", True),
      ("Indirizzo IP", "192.168.1.31", True),
      ("Driver", "Canon Generic PCL6", False),
      ("Scansione verso", "scans@prise.local", True)],
     [("Toner nero", 84, "%"), ("Toner ciano", 61, "%"),
      ("Toner magenta", 58, "%"), ("Toner giallo", 55, "%")],
     []),

    ("Sala riunioni", "Schermo sala riunioni", DeviceKind.DISPLAY,
     "Samsung QM75R 75\"", 3.5, 4.8, "wall",
     [("Ingresso", "HDMI 2", False),
      ("Codice stanza", "PRISE-SALA-01", True)],
     [], []),

    ("Sala riunioni", "Proiettore sala riunioni", DeviceKind.PROJECTOR,
     "Epson EB-L200F", 3.5, 2.5, "ceiling",
     [("Ingresso", "HDMI 1", False),
      ("Indirizzo IP", "192.168.1.44", True)],
     [("Ore lampada", 38, "%")], []),

    ("Officina", "Stampante officina", DeviceKind.PRINTER,
     "HP LaserJet M406dn", 1.5, 8.0, "floor",
     [("Percorso di rete", r"\\PRISE-SRV\HP-OFF-01", True),
      ("Indirizzo IP", "192.168.1.52", True),
      ("Driver", "HP Universal Print Driver PCL6", False)],
     [("Toner nero", 22, "%"), ("Carta", 70, "%")], []),

    ("Ufficio tecnico", "Plotter progetti", DeviceKind.PLOTTER,
     "HP DesignJet T1700 44\"", 7.5, 1.0, "floor",
     [("Percorso di rete", r"\\PRISE-SRV\PLOTTER-01", True),
      ("Indirizzo IP", "192.168.1.61", True),
      ("Driver", "HP DesignJet PostScript", False),
      ("Formato massimo", "A0 / 1118 mm", False)],
     [("Rotolo carta", 45, "m"), ("Inchiostro nero opaco", 66, "%"),
      ("Inchiostro ciano", 71, "%")],
     [Role.STAFF, Role.MANAGER]),

    ("Ufficio tecnico", "Scanner A3", DeviceKind.SCANNER,
     "Fujitsu fi-7300NX", 1.0, 5.0, "floor",
     [("Scansione verso", r"\\PRISE-NAS\Scansioni", True),
      ("Indirizzo IP", "192.168.1.62", True)],
     [], []),

    ("Uffici", "Stampante uffici", DeviceKind.PRINTER,
     "HP LaserJet M404dn", 2.0, 1.5, "floor",
     [("Percorso di rete", r"\\PRISE-SRV\HP-UFF-01", True),
      ("Indirizzo IP", "192.168.1.42", True),
      ("Driver", "HP Universal Print Driver PCL6", False)],
     [("Toner nero", 72, "%"), ("Carta", 90, "%")], []),

    ("Uffici", "Multifunzione a colori", DeviceKind.MFP,
     "Xerox VersaLink C405", 6.5, 1.5, "floor",
     [("Percorso di rete", r"\\PRISE-SRV\XRX-UFF-02", True),
      ("Indirizzo IP", "192.168.1.43", True),
      ("Driver", "Xerox Global Print Driver", False)],
     [("Toner nero", 47, "%"), ("Toner ciano", 12, "%"),
      ("Toner magenta", 39, "%"), ("Toner giallo", 41, "%")],
     [Role.STAFF, Role.MANAGER, Role.HR, Role.ADMIN]),

    ("Uffici", "Access point uffici", DeviceKind.NETWORK,
     "Ubiquiti U6-Pro", 4.0, 3.0, "ceiling",
     [("SSID", "PRISE-Interno", False),
      ("Indirizzo IP", "192.168.1.11", True)],
     [], []),

    ("Sala server", "Switch principale", DeviceKind.NETWORK,
     "Cisco CBS350-24T", 1.5, 1.5, "floor",
     [("Indirizzo IP", "192.168.1.2", True),
      ("Porte", "24x 1GbE + 4x SFP", False)],
     [], [Role.ADMIN]),

    ("Magazzino", "Etichettatrice magazzino", DeviceKind.PRINTER,
     "Zebra ZD421", 4.5, 1.0, "floor",
     [("Percorso di rete", r"\\PRISE-SRV\ZEBRA-MAG-01", True),
      ("Indirizzo IP", "192.168.1.71", True)],
     [("Rotolo etichette", 30, "%")], []),
]


def main() -> None:
    init_db()

    with Session(engine) as session:
        if session.exec(select(Room)).first() is not None:
            print("Office already seeded — nothing to do.")
            return

        rooms = {}
        for name, floor, x, z, width, depth, height in ROOMS:
            room = Room(name=name, floor=floor, x=x, z=z,
                        width=width, depth=depth, height=height)
            session.add(room)
            rooms[name] = room
        session.commit()
        for room in rooms.values():
            session.refresh(room)
            print(f"Created room: {room.name} (floor {room.floor})")

        for (room_name, name, kind, model, x, z, mount,
             endpoints, supplies, access) in DEVICES:
            device = Device(room_id=rooms[room_name].id, name=name, kind=kind,
                            model=model, x=x, z=z, mount=mount)
            session.add(device)
            session.commit()
            session.refresh(device)
            for order, (label, value, copyable) in enumerate(endpoints):
                session.add(DeviceEndpoint(device_id=device.id, label=label,
                                           value=value, copyable=copyable,
                                           sort_order=order))
            for label, level, unit in supplies:
                session.add(DeviceSupply(device_id=device.id, label=label,
                                         level_pct=level, unit=unit))
            for role in access:
                session.add(DeviceAccess(device_id=device.id, role=role))
            print(f"Created {kind.value}: {name} in {room_name}")

        session.commit()
        print(f"Seeded {len(ROOMS)} rooms and {len(DEVICES)} devices.")


if __name__ == "__main__":
    main()
