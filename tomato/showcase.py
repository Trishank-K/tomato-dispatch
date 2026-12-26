"""Public demonstration. Only a disposable loopback process sees its synthetic actors."""

import asyncio
import hashlib
import hmac
import itertools
import json
import logging
import math
import multiprocessing
import os
import secrets
import socket
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from .security import Problem, limits, require

router = APIRouter(prefix="/lab", include_in_schema=False)
log = logging.getLogger(__name__)
# Street intersections in the schematic, in a 1000 x 640 view box.
X = (80, 188, 295, 403, 520, 641, 751, 866, 955)
Y = (60, 139, 221, 312, 401, 491, 582)
SHOPS = (
    ("Slice Society", "Margherita pizza", 349, 1, 4),
    ("Burger Theory", "Double smash burger", 299, 6, 1),
    ("Bao & Bowl", "Chilli garlic noodles", 279, 3, 1),
    ("Saffron House", "Hyderabadi biryani", 399, 6, 5),
    ("Green Fork", "Avocado grain bowl", 259, 1, 2),
    ("Dosa Corner", "Masala dosa", 149, 4, 5),
)
PLACES = (
    ("Indiranagar", 6, 2),
    ("Richmond Town", 3, 4),
    ("Ulsoor", 5, 1),
    ("Shivaji Nagar", 2, 1),
    ("Domlur", 7, 4),
    ("Ashok Nagar", 4, 3),
    ("Langford Town", 2, 5),
    ("Halasuru", 5, 3),
)
NAMES = (
    "Arjun Rao",
    "Meera Nair",
    "Kabir Shah",
    "Diya Roy",
    "Ravi Das",
    "Tara Jain",
    "Aditi Dev",
    "Neel Joshi",
    "Anika Raj",
    "Aman Ali",
    "Riya Sen",
    "Nikhil Iyer",
)
STARTS = [(s[3], s[4]) for s in SHOPS] + [
    (3, 3),
    (5, 4),
    (7, 3),
    (2, 0),
    (0, 3),
    (5, 0),
]


def xy(i, j):
    return [
        X[i] + [0, 17, 6, -13, -2, 16, 4][j],
        Y[j] + [16, 1, -9, 5, 0, -17, 2, 14, -6][i],
    ]


def gps(p):
    return {
        "lat": 12.975 + (320 - p[1]) * 0.000061,
        "lng": 77.61 + (p[0] - 500) * 0.000062,
    }


def route(a, b):
    """Walk the same bent street grid drawn on the client."""
    i, j = a
    x, y = b
    path = [xy(i, j)]
    for nx, ny in [((i + x) // 2, j), ((i + x) // 2, y), (x, y)]:
        while i != nx or j != ny:
            i += (nx > i) - (nx < i)
            j += (ny > j) - (ny < j)
            path.append(xy(i, j))
    return path


def interpolate(path, progress):
    lengths = [math.dist(a, b) for a, b in itertools.pairwise(path)]
    remaining = progress * sum(lengths)
    for a, b, n in zip(path, path[1:], lengths):
        if remaining < n:
            return [round(u + (v - u) * remaining / n, 2) for u, v in zip(a, b)]
        remaining -= n
    return path[-1]


def serve(sock, folder, key):
    # Never inherit credentials or open the evaluator's SQLite file.
    os.environ.update(
        DATABASE_PATH=str(Path(folder) / "city.sqlite"),
        JWT_SECRET=secrets.token_hex(48),
        WEBHOOK_SECRET=key,
        ENABLE_EVAL="true",
        TOMATO_CITY_CHILD="1",
    )
    import uvicorn

    from .board import project
    from .db import transaction
    from .main import app

    @app.get("/private/snapshot", include_in_schema=False)
    def snapshot(request: Request):
        require(
            request.headers.get("x-city") == key, 403, "FORBIDDEN", "Private snapshot"
        )
        with transaction(False) as db:
            return project(db)

    config = uvicorn.Config(
        app,
        log_level="warning",
        access_log=False,
        timeout_keep_alive=20,
        timeout_graceful_shutdown=1,
    )
    uvicorn.Server(config).run(sockets=[sock])


def bearer(actor):
    return {"Authorization": "Bearer " + actor["token"]}


class City:
    def __init__(self):
        self.task = None
        self.snapshot = None
        self.last = 0
        self.orders = {}
        self.lock = asyncio.Lock()
        self.streams = 0

    async def close(self):
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task

    async def run(self):
        with (
            tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder,
            socket.socket() as sock,
        ):
            self.key = secrets.token_hex(32)
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            worker = multiprocessing.get_context("spawn").Process(
                target=serve, args=(sock, folder, self.key), daemon=True
            )
            worker.start()
            try:
                async with httpx.AsyncClient(
                    base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=8
                ) as client:
                    self.client = client
                    for _ in range(150):
                        try:
                            if (await client.get("/health")).is_success:
                                break
                        except httpx.ConnectError:
                            pass
                        await asyncio.sleep(0.08)
                    else:
                        raise TimeoutError("City startup")
                    self.orders = {}
                    await self.seed()
                    started = time.monotonic()
                    while (
                        time.monotonic() - self.last < 90
                        and time.monotonic() - started < 43200
                    ):
                        t = time.monotonic()
                        async with self.lock:
                            await self.tick()
                        await asyncio.sleep(max(0.2, 1.25 - (time.monotonic() - t)))
            except Exception:
                log.exception("Demo city stopped")
            finally:
                self.snapshot = None
                if worker.is_alive():
                    worker.terminate()
                await asyncio.to_thread(worker.join, 3)
                if worker.is_alive():
                    worker.kill()
                    worker.join(1)

    async def post(self, path, actor=None, body=None, **kwargs):
        headers = kwargs.pop("headers", {})
        if actor:
            headers.update(bearer(actor))
        response = await self.client.post(
            "/api/" + path, headers=headers, json=body, **kwargs
        )
        return response.raise_for_status().json()

    async def seed(self):
        result = await self.post(
            "eval/actors",
            body={
                "near": gps([500, 320]),
                "customers": 24,
                "riders": len(NAMES),
                "rider_capacity": 1,
            },
        )
        self.customers = result["customers"]
        self.riders = {a["id"]: a for a in result["riders"]}
        self.positions = dict(zip(self.riders, STARTS))
        self.points = {rid: xy(*pos) for rid, pos in self.positions.items()}
        self.restaurants = []
        for s in SHOPS:
            shop = await self.post(
                "eval/actors", body={"near": gps(xy(*s[3:])), "restaurants": 1}
            )
            self.restaurants.append(shop["restaurants"][0])
        await self.ping()
        self.serial = 1048
        self.delivered = 0
        await asyncio.gather(
            *(
                self.create(i % 6, place, instant=i < 5)
                for i, place in enumerate([0, 1, 6, 3, 4, 2, 5, 7, 1])
            )
        )
        self.orders = dict(
            sorted(self.orders.items(), key=lambda item: item[1]["number"])
        )
        self.next_order = time.monotonic() + 6
        # Allow the real queue worker to reserve the first riders.
        for _ in range(30):
            if (await self.board())["totals"]["pending"] >= 5:
                break
            await asyncio.sleep(0.05)
        await self.tick(initial=True)

    async def create(self, shop, place, instant=False):
        self.serial += 1
        number = self.serial
        actor = self.customers[number % len(self.customers)]
        kitchen = self.restaurants[shop]
        dest = PLACES[place][1:]
        total = SHOPS[shop][2] * 100
        placed = await self.post(
            "orders",
            actor,
            {"restaurant_id": kitchen["id"], "total": total, "dropoff": gps(xy(*dest))},
            headers={"Idempotency-Key": uuid4().hex},
        )
        oid = placed["id"]
        raw = json.dumps(
            {
                "id": uuid4().hex,
                "type": "payment.succeeded",
                "data": {"order_id": oid, "amount": total},
            }
        ).encode()
        stamp = str(int(time.time()))
        sig = hmac.new(
            self.key.encode(), stamp.encode() + b"." + raw, hashlib.sha256
        ).hexdigest()
        await self.post(
            "payments/webhook",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Signature": f"t={stamp},v1={sig}",
            },
        )
        o = self.orders[oid] = {
            "id": oid,
            "number": number,
            "shop": shop,
            "place": place,
            "path": route(SHOPS[shop][3:], dest),
            "ready": time.monotonic() + 7 + (number % 5) * 2,
            "created": placed["created_at"],
            "customer": actor,
            "rider": None,
            "claims": [],
        }
        await self.status(o, "ACCEPTED", kitchen)
        if instant:
            await self.status(o, "READY", kitchen)
        return oid

    async def status(self, o, status, actor):
        await self.post(f"orders/{o['id']}/status", actor, {"status": status})
        o["status"] = status

    async def board(self):
        return (
            (await self.client.get("/private/snapshot", headers={"x-city": self.key}))
            .raise_for_status()
            .json()
        )

    async def ping(self):
        async def move(rid):
            await self.post(
                f"riders/{rid}/location", self.riders[rid], gps(self.points[rid])
            )

        await asyncio.gather(*(move(rid) for rid in self.riders))

    async def claim(self, o, rid, now, initial):
        actor = self.riders[rid]
        path = f"/api/riders/{rid}/offers"
        inbox = (
            (await self.client.get(path, headers=bearer(actor)))
            .raise_for_status()
            .json()
        )
        offer = next((v for v in inbox["offers"] if v["order_id"] == o["id"]), None)
        if not offer:
            return

        async def accept():
            return await self.client.post(
                path + "/" + offer["offer_id"] + "/accept", headers=bearer(actor)
            )

        replies = await asyncio.gather(accept(), accept())
        o["claims"] = [r.status_code for r in replies]
        if 200 not in o["claims"]:
            return
        o["rider"] = rid
        o["pickup"] = route(self.positions[rid], SHOPS[o["shop"]][3:])
        o["since"] = now
        o["seconds"] = 0 if initial and o["shop"] < 4 else 5 + min(10, len(o["pickup"]))

    async def tick(self, initial=False):
        now = time.monotonic()
        active = [o for o in self.orders.values() if o["status"] != "DELIVERED"]
        if now >= self.next_order and len(active) < 10:
            await self.create(self.serial % 6, (self.serial * 3) % len(PLACES))
            self.next_order = now + 6
        await asyncio.gather(
            *(
                self.claim(self.orders[row["id"]], row["offered"], now, initial)
                for row in (await self.board())["orders"]
                if row["offered"] and not self.orders[row["id"]]["rider"]
            )
        )
        for o in active:
            rid = o["rider"]
            if not rid:
                if o["status"] == "ACCEPTED" and now >= o["ready"]:
                    await self.status(o, "READY", self.restaurants[o["shop"]])
                continue
            if o["status"] == "READY" and now - o["since"] >= o["seconds"]:
                await self.status(o, "PICKED_UP", self.riders[rid])
                o["since"] = now - (
                    [12, 24, 19, 6][o["shop"]] if initial and o["shop"] < 4 else 0
                )
                o["seconds"] = 48 + o["shop"] * 2
            carrying = o["status"] == "PICKED_UP"
            elapsed = now - o["since"]
            p = min(1, elapsed / max(1, o["seconds"]))
            self.points[rid] = interpolate(o["path"] if carrying else o["pickup"], p)
            if carrying and p >= 1:
                await self.status(o, "DELIVERED", self.riders[rid])
                self.positions[rid] = PLACES[o["place"]][1:]
                self.delivered += 1
        await self.ping()
        board = await self.board()
        rows = {row["id"]: row for row in board["orders"]}
        for oid in list(self.orders)[:-60]:
            if oid not in rows:
                del self.orders[oid]
        self.snapshot = {
            "at": board["at"],
            "delivered": self.delivered,
            "totals": board["totals"],
            "shops": [
                {"name": s[0], "dish": s[1], "price": s[2], "xy": xy(*s[3:])}
                for s in SHOPS
            ],
            "places": [{"name": p[0], "xy": xy(*p[1:])} for p in PLACES],
            "grid": [[xy(i, j) for i in range(len(X))] for j in range(len(Y))],
            "fleet": [
                {"id": rid, "name": name, "xy": self.points[rid]}
                for rid, name in zip(self.riders, NAMES)
            ],
            "orders": [
                {
                    **{
                        k: o[k]
                        for k in (
                            "id",
                            "number",
                            "created",
                            "shop",
                            "place",
                            "rider",
                            "claims",
                            "status",
                        )
                    },
                    "path": o["path"] if o["status"] != "DELIVERED" else [],
                    "pickup": o.get("pickup", []) if o["status"] == "READY" else [],
                    "eta": rows.get(oid, {}).get("eta", 0),
                }
                for oid, o in self.orders.items()
            ],
            "events": board["events"],
        }
        self.response = JSONResponse(
            self.snapshot, headers={"Cache-Control": "no-store"}
        )


def city(request):
    require(os.getenv("TOMATO_CITY_CHILD") != "1", 404, "NOT_FOUND", "Unavailable")
    sim = request.app.state.city
    sim.last = time.monotonic()
    if not sim.task or sim.task.done():
        sim.task = asyncio.create_task(sim.run())
    return sim


@router.get("/state")
async def state(request: Request):
    sim = city(request)
    for _ in range(150):
        if sim.snapshot:
            return sim.response
        if sim.task.done():
            break
        await asyncio.sleep(0.1)
    raise Problem(503, "WARMING", "City is starting")


class Ticket(BaseModel, extra="forbid"):
    shop: int = Field(ge=0, lt=len(SHOPS))
    place: int = Field(ge=0, lt=len(PLACES))
    instant: bool = False


@router.post("/orders")
async def create(request: Request, body: Ticket):
    sim = city(request)
    async with sim.lock:
        require(sim.snapshot, 503, "WARMING", "City is starting")
        limits.check("demo-order", "city", 6, 0.25)
        require(
            sim.snapshot["totals"]["active"] < 16,
            429,
            "BUSY",
            "All demo slots are busy",
        )
        oid = await sim.create(body.shop, body.place, body.instant)
        await sim.tick()
        return {"id": oid, "state": sim.snapshot}


class Question(BaseModel, extra="forbid"):
    question: str = Field(min_length=1, max_length=300)


@router.post("/orders/{oid}/ask")
async def ask(oid: str, body: Question, request: Request):
    sim = city(request)
    limits.check("demo-chat", "city", 8, 0.5)
    require(sim.snapshot and oid in sim.orders, 404, "NOT_FOUND", "Demo order ended")
    return await sim.post(
        "support/ask",
        sim.orders[oid]["customer"],
        {"order_id": oid, "question": body.question},
    )


@router.get("/orders/{oid}/track")
async def track(oid: str, request: Request):
    sim = city(request)
    require(sim.snapshot and oid in sim.orders, 404, "NOT_FOUND", "Demo order ended")
    require(sim.streams < 64, 429, "BUSY", "Too many viewers")
    customer = sim.orders[oid]["customer"]
    sim.streams += 1
    try:
        req = sim.client.build_request(
            "GET", f"/api/orders/{oid}/track", headers=bearer(customer), timeout=25
        )
        upstream = await sim.client.send(req, stream=True)
        if not upstream.is_success:
            await upstream.aclose()
            raise Problem(
                upstream.status_code, "TRACKING_BUSY", "Please retry tracking"
            )
    except BaseException:
        sim.streams -= 1
        raise

    class Relay(StreamingResponse):
        async def __call__(self, scope, receive, send):
            try:
                await super().__call__(scope, receive, send)
            finally:
                sim.streams -= 1
                await upstream.aclose()

    return Relay(
        upstream.aiter_bytes(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )
