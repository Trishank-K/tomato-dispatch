"""Black-box evaluator workload. Only the public API is used for operations and checks."""

import argparse
import asyncio
import hashlib
import hmac
import json
import math
import os
import time
import uuid
from contextlib import nullcontext

import aiohttp
from dotenv import load_dotenv

from scripts.sandbox import TEST_SECRET, sandbox


def auth(actor):
    return {"Authorization": "Bearer " + actor["token"]}


def signed(body, secret=TEST_SECRET, stamp=None):
    stamp = str(int(time.time()) if stamp is None else stamp)
    digest = hmac.new(
        secret.encode(), stamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    return {"X-Signature": f"t={stamp},v1={digest}", "Content-Type": "application/json"}


async def simulate(
    api, n, nr, duration, capacity, hold, ignore, mixed, speed, inbox=None
):
    start = time.monotonic()

    def elapsed():
        return time.monotonic() - start

    near = {"lat": 12.9716, "lng": 77.5946}

    async def post(path, **kwargs):
        async with api.post(path, **kwargs) as result:
            result.raise_for_status()
            return await result.json()

    async def get(path, who, client=api):
        async with client.get(path, headers=auth(who)) as result:
            result.raise_for_status()
            return await result.json()

    async def claim(path, r):
        async with api.post(path, headers=auth(r)) as result:
            return result.status, await result.json()

    actors = await post(
        "/api/eval/actors",
        json={
            "riders": nr // 2 if mixed else nr,
            "customers": n,
            "restaurants": 10,
            "near": near,
            "rider_capacity": capacity,
        },
    )
    riders, shops, buyers = actors["riders"], actors["restaurants"], actors["customers"]
    if mixed:
        cohort = await post(
            "/api/eval/actors",
            json={"riders": nr - len(riders), "rider_capacity": 1, "near": near},
        )
        riders.extend(cohort["riders"])
    assert len(riders) == nr
    ignored = set()
    rerouted = set()
    first_offers = {}
    positions = {}
    claimed = {}
    active = {r["id"]: set() for r in riders}
    delivered = set()
    orders = {}
    offer_latencies = []
    latencies = []
    peak = pings = 0
    reads = empty = 0
    concurrency = asyncio.Semaphore(16)

    async def status(oid, who, value):
        return await post(
            f"/api/orders/{oid}/status", headers=auth(who), json={"status": value}
        )

    async def checkout(i):
        if duration:
            await asyncio.sleep(duration * i / n)
        async with concurrency:
            buyer = buyers[i]
            shop = shops[i % len(shops)]
            point = {
                "lat": near["lat"] + 0.01 * math.sin(i),
                "lng": near["lng"] + 0.01 * math.cos(i),
            }
            order = await post(
                "/api/orders",
                headers={**auth(buyer), "Idempotency-Key": str(i)},
                json={"restaurant_id": shop["id"], "total": 500 + i, "dropoff": point},
            )
            oid = order["id"]
            assert oid not in orders
            orders[oid] = buyer
            body = json.dumps(
                {
                    "id": uuid.uuid4().hex,
                    "type": "payment.succeeded",
                    "data": {"order_id": oid, "amount": order["total"]},
                }
            ).encode()
            await post(
                "/api/payments/webhook",
                data=body,
                headers=signed(body, os.environ["WEBHOOK_SECRET"]),
            )
            await status(oid, shop, "ACCEPTED")
            await status(oid, shop, "READY")

    async def move(i, r):
        nonlocal pings
        t = elapsed()
        pos = {
            "lat": near["lat"] + 0.006 * math.sin(i + t / 30),
            "lng": near["lng"] + 0.006 * math.cos(i + t / 30),
        }
        if speed:
            pos = positions.setdefault(r["id"], pos)
        await post("/api/riders/" + r["id"] + "/location", json=pos, headers=auth(r))
        pings += 1

    done = asyncio.Event()

    async def heartbeat(i, r):
        next_ping = elapsed() + 5
        while not done.is_set():
            try:
                await asyncio.wait_for(done.wait(), max(0, next_ping - elapsed()))
            except TimeoutError:
                await move(i, r)
                next_ping += 5

    async def ride(i, r):
        nonlocal peak, reads, empty
        rid = r["id"]
        path = "/api/riders/" + rid + "/offers"
        await asyncio.sleep(i / nr)
        last_move = elapsed()
        while len(delivered) < n:
            # Never park a rider following an active route.
            waiting = inbox is not None and not active[rid] and i >= ignore
            query = "?timing=true&wait=10" if waiting else "?timing=true"
            reads += 1
            offers = (await get(path + query, r, inbox if waiting else api))["offers"]
            empty += int(not offers)
            if waiting and speed:
                last_move = elapsed()  # Time waiting for a job is not travel time.
            assert len(offers) + len(active[rid]) <= r["capacity"], (
                "reservation overflow"
            )
            for offer in offers:
                oid = offer["order_id"]
                first_offers.setdefault(oid, offer["offered_at"])
                if i < ignore:
                    ignored.add(offer["offer_id"])
                    continue
                url = path + "/" + offer["offer_id"] + "/accept"
                # Compete two network requests for each reservation.
                replies = await asyncio.gather(claim(url, r), claim(url, r))
                if all(code == 409 for code, _ in replies):
                    # A pickup or movement since reservation can invalidate the
                    # batch. One request must release it and the other see it closed.
                    assert {body["error"]["code"] for _, body in replies} == {
                        "ROUTE_CHANGED",
                        "OFFER_CLOSED",
                    }, replies
                    assert offer["offer_id"] not in rerouted
                    rerouted.add(offer["offer_id"])
                    continue
                assert sorted(code for code, _ in replies) == [200, 409], replies
                winner = next(body for code, body in replies if code == 200)
                assert winner["id"] == oid and winner["rider_id"] == rid
                assert oid not in claimed, "double assignment"
                claimed[oid] = rid
                offer_latencies.append(first_offers[oid] - winner["updated_at"])
                latencies.append(winner["assigned_at"] - winner["updated_at"])
                active[rid].add(oid)
                peak = max(peak, len(active[rid]))
                assert len(active[rid]) <= r["capacity"], "capacity overflow"
                if not speed:
                    await status(oid, r, "PICKED_UP")
            if not active[rid]:
                last_move = elapsed()
            elif speed:
                # Follow the server's remaining route at the specified effective speed.
                stop = (await get("/api/riders/" + rid + "/route", r))["stops"][0]
                pos = positions[rid]
                dy, dx = stop["lat"] - pos["lat"], stop["lng"] - pos["lng"]
                km = 111.195 * math.hypot(dy, dx * math.cos(math.radians(pos["lat"])))
                now = elapsed()
                ratio = min(1, speed * (now - last_move) / 3600 / max(1e-9, km))
                last_move = now
                pos["lat"] += ratio * dy
                pos["lng"] += ratio * dx
                if ratio == 1:
                    await move(i, r)
                    oid = stop["order_id"]
                    if stop["action"] == "pickup":
                        await status(oid, r, "PICKED_UP")
                    else:
                        await status(oid, r, "DELIVERED")
                        active[rid].remove(oid)
                        delivered.add(oid)
                        if len(delivered) == n:
                            done.set()
            else:
                await asyncio.sleep(hold)
                for oid in list(active[rid]):
                    await status(oid, r, "DELIVERED")
                    active[rid].remove(oid)
                    delivered.add(oid)
                    if len(delivered) == n:
                        done.set()
            if not waiting:
                await asyncio.sleep(0.4)

    await asyncio.gather(*(move(i, r) for i, r in enumerate(riders)))
    async with asyncio.TaskGroup() as group:
        riders_running = []
        for i, r in enumerate(riders):
            riders_running.append(group.create_task(ride(i, r)))
            group.create_task(heartbeat(i, r))
        for i in range(n):
            group.create_task(checkout(i))
        if inbox is not None:
            await done.wait()
            # All deliveries are complete. Do not charge idle wait time to verification.
            for task in riders_running:
                task.cancel()

    async def verify(oid, buyer):
        async with concurrency:
            final = await get("/api/orders/" + oid, buyer)
            assert final["status"] == "DELIVERED" and final["rider_id"] == claimed[oid]

    await asyncio.gather(*(verify(oid, buyer) for oid, buyer in orders.items()))
    assert len(orders) == len(delivered) == len(claimed) == n
    print(
        json.dumps(
            {
                "orders": n,
                "riders": len(riders),
                "delivered": len(delivered),
                "location_writes": pings,
                "long_poll": inbox is not None,
                "offer_reads": reads,
                "empty_offer_reads": empty,
                "ignored_offers": len(ignored),
                "route_changes": len(rerouted),
                "mixed_capacity": mixed,
                "speed_kmh": speed,
                "ready_to_offer_max_s": round(max(offer_latencies), 3),
                "duplicate_claims_rejected": len(claimed),
                "peak_load": peak,
                "ready_to_offer_p95_s": round(
                    sorted(offer_latencies)[math.ceil(0.95 * n) - 1], 3
                ),
                "ready_to_claim_p95_s": round(
                    sorted(latencies)[math.ceil(0.95 * n) - 1], 3
                ),
                "elapsed_s": round(elapsed(), 3),
            },
            indent=2,
        )
    )


async def run(url, args):
    def session(limit):
        return aiohttp.ClientSession(
            base_url=url,
            timeout=aiohttp.ClientTimeout(total=20),
            connector=aiohttp.TCPConnector(limit=limit),
        )

    # An idle HTTP/1.1 wait consumes a socket. Keep the original 24 connections
    # available for GPS, order transitions and competing claims.
    async with (
        session(24) as api,
        session(args.riders) if args.long_poll else nullcontext() as inbox,
    ):
        await asyncio.wait_for(
            simulate(
                api,
                args.orders,
                args.riders,
                args.duration,
                args.capacity,
                args.hold,
                args.ignore_riders,
                args.mixed_capacity,
                args.speed_kmh,
                inbox,
            ),
            timeout=args.timeout,
        )


if __name__ == "__main__":
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url",
        help="Dedicated empty eval instance. Defaults to an isolated local server.",
    )
    parser.add_argument("--orders", type=int, default=200)
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument(
        "--long-poll",
        action="store_true",
        help="Use wait=10 for idle riders with a separate pool of offer connections",
    )
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--capacity", type=int, choices=range(1, 11), default=2)
    parser.add_argument(
        "--hold",
        type=float,
        default=1,
        help="Seconds in transit per simulated delivery batch",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=0,
        help="Spread order arrivals over this many seconds",
    )
    parser.add_argument(
        "--ignore-riders",
        type=int,
        default=0,
        help="Riders who keep pinging but never claim offers",
    )
    parser.add_argument(
        "--mixed-capacity", action="store_true", help="Half of the fleet has one slot"
    )
    parser.add_argument(
        "--speed-kmh",
        type=float,
        default=0,
        help="Follow real route stops at this effective speed instead of a fixed hold",
    )
    args = parser.parse_args()
    if not (
        1 <= args.orders <= 1000
        and 1 <= args.riders <= 1000
        and 0 <= args.ignore_riders < args.riders
        and 0 <= args.speed_kmh < 10000
        and 0 <= args.duration < args.timeout
        and 0 <= args.hold < args.timeout
    ):
        parser.error(
            "Use 1-1000 actors per type and a nonnegative duration below the timeout"
        )
    with nullcontext(args.url) if args.url else sandbox(isolate=True) as base:
        asyncio.run(run(base, args))
