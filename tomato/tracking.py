import asyncio
import itertools
import json
import math
import time

from fastapi import APIRouter, Header, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from .db import OFFLINE, transaction
from .dispatch import distance
from .models import Route
from .orders import lookup
from .security import User, authorize, require

router = APIRouter()
END = {"CANCELLED", "DELIVERED"}


def plan(db, rider, fix):
    """Shortest feasible sequence for up to two orders. Pickups precede their drops."""
    stops = []
    for o in db.execute(
        """SELECT o.id,o.status,o.lat,o.lng,a.lat x,a.lng y
        FROM orders o JOIN actors a ON a.id=o.restaurant
        WHERE rider=? AND status IN ('READY','PICKED_UP') ORDER BY o.assigned,o.id""",
        (rider,),
    ):
        if o["status"] == "READY":
            stops.append((o["id"], "pickup", o["x"], o["y"]))
        stops.append((o["id"], "dropoff", o["lat"], o["lng"]))

    def priced(sequence):
        lat, lng = fix["lat"], fix["lng"]
        seconds = 0
        result = []
        for oid, action, x, y in sequence:
            # 22 km/h, 25% road detour, 45s service time per stop
            seconds += distance(lat, lng, x, y) * 1.25 * 3600 / 22 + 45
            result.append(
                {
                    "order_id": oid,
                    "action": action,
                    "lat": x,
                    "lng": y,
                    "eta_seconds": math.ceil(seconds),
                }
            )
            lat, lng = x, y
        return seconds, result

    if len(stops) > 4:
        return priced(stops)[1]

    def legal(seq):
        pickup = {
            oid: i for i, (oid, action, *_) in enumerate(seq) if action == "pickup"
        }
        return all(
            pickup.get(oid, -1) < i
            for i, (oid, action, *_) in enumerate(seq)
            if action == "dropoff"
        )

    sequences = filter(legal, itertools.permutations(stops))
    return min(map(priced, sequences), key=lambda pair: pair[0])[1]


def snapshot(db, o, now):
    data = {
        "order_id": o["id"],
        "status": o["status"],
        "paid": bool(o["paid"]),
        "rider_id": o["rider"],
        "location": None,
        "online": None,
        "eta_seconds": 0 if o["status"] == "DELIVERED" else None,
    }
    if not o["rider"] or o["status"] in END:
        return data
    fix = db.execute("SELECT * FROM fixes WHERE rider=?", (o["rider"],)).fetchone()
    data["online"] = bool(fix and now - fix["seen"] < OFFLINE)
    if data["online"]:
        data["location"] = {
            "lat": fix["lat"],
            "lng": fix["lng"],
            "seen_at": fix["seen"],
        }
        data["eta_seconds"] = next(
            stop["eta_seconds"]
            for stop in plan(db, o["rider"], fix)
            if stop["order_id"] == o["id"] and stop["action"] == "dropoff"
        )
    return data


@router.get("/riders/{id}/route", tags=["Riders"], response_model=Route)
def route(id: str, user: User):
    """Ordered pickup and drop-off waypoints with cumulative travel estimates."""
    authorize(user, "rider", id)
    with transaction(False) as db:
        fix = db.execute("SELECT * FROM fixes WHERE rider=?", (id,)).fetchone()
        require(
            fix and time.time() - fix["seen"] < OFFLINE,
            409,
            "OFFLINE",
            "Send a fresh location",
        )
        return {"stops": plan(db, id, fix)}


def owned(db, id, user):
    order = lookup(db, id, user)
    require(
        user["role"] in ("customer", "admin"),
        403,
        "FORBIDDEN",
        "Customer or admin only",
    )
    return order


def read_tracking(id, user, cursor):
    with transaction(False) as db:
        current = snapshot(db, owned(db, id, user), time.time())
        latest = (
            db.execute(
                "SELECT max(seq) FROM events WHERE order_id=?", (id,)
            ).fetchone()[0]
            or 0
        )
        missed = []
        if cursor is not None and cursor < latest:
            rows = db.execute(
                """SELECT * FROM events WHERE order_id=? AND seq>? AND seq<? ORDER BY seq""",
                (id, cursor, latest),
            )
            for row in rows:
                missed.append(
                    (
                        row["seq"],
                        {
                            "order_id": id,
                            "status": row["status"],
                            "paid": bool(row["paid"]),
                            "rider_id": row["rider"],
                            "online": None,
                            "location": None,
                            "eta_seconds": None,
                            "replay": True,
                        },
                    )
                )
        return missed, latest, current


@router.get(
    "/orders/{id}/track",
    tags=["Tracking"],
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {"text/event-stream": {}},
            "description": "Full snapshots on connect and on change",
        }
    },
)
async def track(
    id: str,
    user: User,
    request: Request,
    last_event_id: int | None = Header(None, ge=0, le=2**63 - 1),
):
    """SSE. Last-Event-ID replays missed workflow events before the live snapshot.
    Position updates reuse the workflow ID. Closes on terminal status."""
    first = await run_in_threadpool(read_tracking, id, user, last_event_id)

    def frame(seq, data):
        return f"id: {seq}\ndata: " + json.dumps(data, separators=(",", ":")) + "\n\n"

    async def stream():
        missed, seq, current = first
        last = None
        sent = 0
        while time.time() < user["exp"]:
            for number, event in missed:
                yield frame(number, event)
            if current != last or missed:
                yield frame(seq, current)
                last = current
                sent = time.monotonic()
            elif time.monotonic() - sent >= 10:
                yield ": keepalive\n\n"
                sent = time.monotonic()
            if current["status"] in END:
                return
            await asyncio.sleep(0.5)
            if await request.is_disconnected():
                return
            missed, seq, current = await run_in_threadpool(read_tracking, id, user, seq)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
