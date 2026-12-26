"""Exercise 500 concurrent HTTP streams across 100 moving deliveries."""

import asyncio
import json
import time

import aiohttp

from scripts.sandbox import sandbox
from scripts.simulate import auth, signed


async def exercise(base, deliveries=100, copies=5):
    async with aiohttp.ClientSession(
        base_url=base,
        connector=aiohttp.TCPConnector(limit=0),
        timeout=aiohttp.ClientTimeout(total=60),
    ) as api:

        async def post(path, actor=None, **kwargs):
            headers = kwargs.pop("headers", {})
            if actor:
                headers.update(auth(actor))
            async with api.post("/api/" + path, headers=headers, **kwargs) as res:
                res.raise_for_status()
                return await res.json()

        actors = await post(
            "eval/actors",
            json={
                "near": {"lat": 12, "lng": 77},
                "riders": deliveries,
                "rider_capacity": 1,
                "customers": deliveries,
                "restaurants": 1,
            },
        )
        shop = actors["restaurants"][0]
        buyers = {}
        for i, buyer in enumerate(actors["customers"]):
            oid = (
                await post(
                    "orders",
                    buyer,
                    json={"restaurant_id": shop["id"], "total": 50},
                    headers={"Idempotency-Key": str(i)},
                )
            )["id"]
            buyers[oid] = buyer
            raw = json.dumps(
                {
                    "id": oid,
                    "type": "payment.succeeded",
                    "data": {"order_id": oid, "amount": 50},
                }
            ).encode()
            await post("payments/webhook", data=raw, headers=signed(raw))
            for s in ["ACCEPTED", "READY"]:
                await post("orders/" + oid + "/status", shop, json={"status": s})

        async def claim(rider):
            path = "/api/riders/" + rider["id"] + "/offers"
            for _ in range(100):
                async with api.get(path, headers=auth(rider)) as res:
                    offers = (await res.json())["offers"]
                if offers:
                    break
                await asyncio.sleep(0.05)
            offer = offers[0]
            await post(path[5:] + "/" + offer["offer_id"] + "/accept", rider)
            return offer["order_id"], rider

        pairs = dict(await asyncio.gather(*(claim(r) for r in actors["riders"])))
        ready = asyncio.Event()
        n = 0
        gate = asyncio.Semaphore(40)

        async def watch(oid):
            nonlocal n

            async def frame(res):
                async for line in res.content:
                    if line.startswith(b"data:"):
                        return json.loads(line[5:])
                raise AssertionError("stream closed early")

            async with gate:
                res = await api.get(
                    "/api/orders/" + oid + "/track", headers=auth(buyers[oid])
                )
                res.raise_for_status()
                first = await frame(res)
                assert first["rider_id"] == pairs[oid]["id"]
                n += 1
                if n == deliveries * copies:
                    ready.set()
            try:
                second = await frame(res)
                assert second["location"]["lat"] == 12.002 and second["order_id"] == oid
                assert second["eta_seconds"] > first["eta_seconds"]
                return time.time() - second["location"]["seen_at"]
            finally:
                res.close()

        async def move():
            await ready.wait()
            await asyncio.gather(
                *(
                    post(
                        "riders/" + r["id"] + "/location",
                        r,
                        json={"lat": 12.002, "lng": 77},
                    )
                    for r in pairs.values()
                )
            )

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(move())
            readers = [
                tasks.create_task(watch(oid)) for oid in pairs for _ in range(copies)
            ]
        samples = sorted(t.result() for t in readers)
        print(
            f"{len(samples)} streams, GPS receipt to event p95 {samples[int(0.95 * n) - 1]:.3f}s, max {max(samples):.3f}s"
        )


if __name__ == "__main__":
    with sandbox(isolate=True) as base:
        asyncio.run(asyncio.wait_for(exercise(base), 90))
