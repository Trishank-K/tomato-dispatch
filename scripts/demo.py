"""Disposable loopback-only city. The dashboard reads actual orders created over HTTP."""

import argparse
import json
import math
import random
import time
from uuid import uuid4

import httpx
from fastapi import Response

from scripts.sandbox import sandbox
from scripts.simulate import auth, signed
from tomato.board import project
from tomato.db import transaction
from tomato.main import app

SHOPS = [
    ("Copper Kettle", 0.16, 0.24),
    ("Saffron House", 0.49, 0.27),
    ("Mint Kitchen", 0.77, 0.22),
    ("The Dosa Club", 0.29, 0.62),
    ("Basil & Co.", 0.61, 0.54),
    ("Brick Oven", 0.84, 0.73),
    ("Café Luma", 0.46, 0.79),
]
NAMES = [
    "Anil",
    "Mira",
    "Dev",
    "Aarav",
    "Isha",
    "Ravi",
    "Kabir",
    "Aditi",
    "Arun",
    "Rohan",
    "Sana",
    "Priya",
    "Rahul",
    "Iqbal",
    "Kiran",
    "Meera",
    "Sia",
    "Jaya",
    "Arjun",
    "Leela",
]


def point(x, y):
    return {"lat": 12.978 + (0.5 - y) * 0.046, "lng": 77.595 + (x - 0.5) * 0.084}


def drive(api, names, viewed):
    rng = random.Random(91)

    def post(path, who=None, body=None, **kwargs):
        headers = kwargs.pop("headers", {})
        if who:
            headers.update(auth(who))
        return (
            api.post("/api/" + path, headers=headers, json=body, **kwargs)
            .raise_for_status()
            .json()
        )

    fleet = post(
        "eval/actors",
        body={"riders": len(NAMES), "customers": 30, "near": point(0.5, 0.5)},
    )
    riders = fleet["riders"]
    positions = {}
    routes = {}
    shops = []
    for shop, x, y in SHOPS:
        restaurant = post("eval/actors", body={"restaurants": 1, "near": point(x, y)})[
            "restaurants"
        ][0]
        names[restaurant["id"]] = shop
        shops.append(restaurant)
    for i, r in enumerate(riders):
        rid = r["id"]
        names[rid] = NAMES[i]
        positions[rid] = point(
            0.10 + 0.195 * (i % 5) + rng.uniform(-0.05, 0.05),
            0.15 + 0.22 * (i // 5) + rng.uniform(-0.06, 0.06),
        )
        post(f"riders/{rid}/location", r, positions[rid])
    prep = {}

    def status(oid, who, state):
        post(f"orders/{oid}/status", who, {"status": state})

    def create(i, ready):
        shop = shops[i % len(shops)]
        customer = rng.choice(fleet["customers"])
        order = post(
            "orders",
            customer,
            {
                "restaurant_id": shop["id"],
                "total": rng.randint(120, 780) * 100,
                "dropoff": point(rng.uniform(0.08, 0.92), rng.uniform(0.12, 0.88)),
            },
            headers={"Idempotency-Key": uuid4().hex},
        )
        oid = order["id"]
        raw = json.dumps(
            {
                "id": uuid4().hex,
                "type": "payment.succeeded",
                "data": {"order_id": oid, "amount": order["total"]},
            }
        ).encode()
        post("payments/webhook", content=raw, headers=signed(raw))
        status(oid, shop, "ACCEPTED")
        if ready:
            status(oid, shop, "READY")
        else:
            prep[oid] = (shop, time.monotonic() + rng.uniform(12, 24))

    for i in range(12):
        create(i, i < 9)
    serial = 12
    next_order = time.monotonic() + 5
    last = 0
    while True:
        now = time.monotonic()
        if now - viewed[0] > 90:
            time.sleep(0.5)
            last = 0
            continue
        for oid, (shop, deadline) in list(prep.items()):
            if now >= deadline:
                status(oid, shop, "READY")
                del prep[oid]
        if now >= next_order:
            create(serial, False)
            serial += 1
            next_order = now + rng.uniform(4, 7)
        for i, r in enumerate(riders):
            rid = r["id"]
            path = f"/api/riders/{rid}"
            p = positions[rid]
            if not last:
                post(f"riders/{rid}/location", r, p)
            offers = (
                api.get(path + "/offers", headers=auth(r))
                .raise_for_status()
                .json()["offers"]
            )
            refresh = False
            for offer in offers:
                res = api.post(
                    path + "/offers/" + offer["offer_id"] + "/accept", headers=auth(r)
                )
                if res.status_code != 409:
                    res.raise_for_status()
                    refresh = True
            if refresh or rid not in routes or not last:
                routes[rid] = (
                    api.get(path + "/route", headers=auth(r))
                    .raise_for_status()
                    .json()["stops"]
                )
            stops = routes[rid]
            if stops:
                dest = stops[0]
                dy, dx = dest["lat"] - p["lat"], dest["lng"] - p["lng"]
                ratio = min(1, 0.00115 / max(0.00001, math.hypot(dy, dx)))
                p["lat"] += dy * ratio
                p["lng"] += dx * ratio
                if ratio == 1:
                    status(
                        dest["order_id"],
                        r,
                        "PICKED_UP" if dest["action"] == "pickup" else "DELIVERED",
                    )
                    routes.pop(rid, None)
            else:
                p["lat"] += 0.00021 * math.sin(now / 10 + i)
                p["lng"] += 0.00022 * math.cos(now / 10 + i)
            post(f"riders/{rid}/location", r, p)
        last = now
        time.sleep(max(0.1, 1.8 - (time.monotonic() - now)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8010)
    args = parser.parse_args()
    names = {}
    viewed = [time.monotonic()]

    # This route exists only on the ephemeral demo process. Never enable on the main API.
    @app.get("/demo/board", include_in_schema=False)
    def demo(response: Response, search: str = "", focus: str = ""):
        viewed[0] = time.monotonic()
        response.headers["Cache-Control"] = "no-store"
        with transaction(False) as db:
            return project(db, names, search, focus)

    with (
        sandbox(port=args.port) as base,
        httpx.Client(base_url=base, trust_env=False, timeout=8) as api,
    ):
        print(f"{base}/ops/?demo=1", flush=True)
        drive(api, names, viewed)


if __name__ == "__main__":
    main()
