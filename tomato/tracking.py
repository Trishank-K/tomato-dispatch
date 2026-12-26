import asyncio
import json
import time

from fastapi import APIRouter, Header
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from . import live
from .db import OFFLINE, transaction
from .models import Route, StreamEvent
from .orders import lookup
from .routing import plan
from .security import User, authenticated, authorize, require, valid

router = APIRouter()
END = {"CANCELLED", "DELIVERED"}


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
    with authenticated(user) as db:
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


def read_tracking(id):
    with transaction(False) as db:
        current = snapshot(db, lookup(db, id), time.time())
        event = db.execute(
            "SELECT seq,occurred_at FROM events WHERE order_id=? ORDER BY seq DESC LIMIT 1",
            (id,),
        ).fetchone()
        latest = event["seq"] if event else 0
        current["occurred_at"] = event["occurred_at"] if event else None
        return latest, current


def replay(id, cursor, latest):
    with transaction(False) as db:
        missed = []
        if latest > cursor + 1:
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
                            "occurred_at": row["occurred_at"],
                        },
                    )
                )
        return missed


@router.get(
    "/orders/{id}/track",
    tags=["Tracking"],
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {
                "text/event-stream": {
                    "schema": {"type": "string"},
                    "x-sse-data-schema": StreamEvent.model_json_schema(
                        ref_template="#/components/schemas/{model}"
                    ),
                    "example": 'id: 4\ndata: {"order_id":"abc","status":"READY","paid":true,"rider_id":null,"location":null,"online":null,"eta_seconds":null}\n\n',
                }
            },
            "description": "Full snapshots on connect and on change",
        }
    },
)
async def track(
    id: str,
    user: User,
    last_event_id: int | None = Header(None, ge=0, le=2**63 - 1),
):
    """SSE. Each data line carries an order snapshot. Last-Event-ID replays missed
    workflow events with replay=true and no historical coordinates before current data.
    Position updates reuse the workflow ID. Closes on terminal status or session expiry."""

    def permitted():
        with transaction(False) as db:
            owned(db, id, user)
            return valid(db, user)

    require(await run_in_threadpool(permitted), 401, "UNAUTHORIZED", "Token revoked")
    channel = live.subscribe(id, user["sub"])

    def frame(seq, data):
        return f"id: {seq}\ndata: " + json.dumps(data, separators=(",", ":")) + "\n\n"

    async def stream():
        last = None
        cursor = last_event_id
        sent = 0
        while time.time() < user["exp"]:
            (seq, current), watch, delay = await channel.read(read_tracking)
            if (
                not await channel.permitted(user, permitted, watch)
                or time.time() >= user["exp"]
            ):
                return
            if cursor is not None and seq > cursor + 1:
                for number, event in await run_in_threadpool(replay, id, cursor, seq):
                    yield frame(number, event)
            if current != last or seq != cursor:
                yield frame(seq, current)
                last = current
                sent = time.monotonic()
            elif time.monotonic() - sent >= 10:
                yield ": keepalive\n\n"
                sent = time.monotonic()
            cursor = seq
            if current["status"] in END:
                return
            try:
                await asyncio.wait_for(
                    watch.wait(), timeout=min(delay, max(0, user["exp"] - time.time()))
                )
            except TimeoutError:
                pass

    return live.Stream(stream(), channel, user["sub"])
