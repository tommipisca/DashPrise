"""WebSocket connection registry for live facility status updates.

Kept deliberately simple (a plain in-memory set) since DashPrise runs as
a single process on a local network for a small number of simultaneous
users — no need for the pub/sub-over-Redis machinery a multi-process or
multi-server deployment would require. If DashPrise ever needs to scale
past one process, this is the piece that would have to change.
"""

import json
from typing import Any


def facility_payload(facility) -> dict:
    """Canonical shape for a "facility_update" WebSocket broadcast.

    Used by both the acknowledge endpoint (routers/facilities.py) and
    the background simulator (simulation.py) — the two sources of every
    facility status change — so they can't drift out of sync with each
    other. (They briefly did during development: one broadcast used
    "id", the other "facility_id", and the front-end only understood
    one of them, so acknowledging an alarm silently failed to update
    the page even though the database was correct. Caught by the
    WebSocket integration test, not by eye.)
    """
    return {
        "type": "facility_update",
        "facility_id": facility.id,
        "region": facility.region,
        "status": facility.status.value,
        "acknowledged_by": facility.acknowledged_by,
    }


def device_payload(device) -> dict:
    """Canonical shape for a "device_update" WebSocket broadcast.

    Lives here beside facility_payload() for exactly the reason recorded
    above: two call sites building the same message independently is how the
    facility broadcast once drifted on a key name and silently broke the live
    UI. One helper, one shape.

    Both message types travel over the SAME ConnectionManager, so every
    client has to dispatch on "type" and ignore what isn't theirs (see
    static/app.js and static/office3d.js).
    """
    return {
        "type": "device_update",
        "device_id": device.id,
        "status": device.status.value,
    }


class ConnectionManager:
    def __init__(self) -> None:
        self._connections: set = set()

    async def connect(self, websocket) -> None:
        await websocket.accept()
        self._connections.add(websocket)

    def disconnect(self, websocket) -> None:
        self._connections.discard(websocket)

    async def broadcast(self, message: dict[str, Any]) -> None:
        payload = json.dumps(message)
        # Iterate over a copy of the set: a failed send below calls
        # disconnect(), which mutates self._connections — doing that
        # while iterating the live set would raise "set changed size
        # during iteration".
        for connection in list(self._connections):
            try:
                await connection.send_text(payload)
            except Exception:
                # Most likely the client navigated away or closed the
                # tab without a clean WebSocket close handshake. Drop
                # them silently rather than letting one dead connection
                # break the broadcast for everyone else.
                self.disconnect(connection)


# One shared instance for the whole app — imported by both the WebSocket
# route (to register new connections) and the simulator/acknowledge
# endpoint (to broadcast changes to everyone currently connected).
manager = ConnectionManager()
