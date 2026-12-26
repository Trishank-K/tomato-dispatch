"""Standalone evaluator for a dedicated test API. Creates actors and a paid test order."""

import argparse
import hashlib
import hmac
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import urlsplit
from uuid import uuid4

import httpx


def verify(base, *, hosted=False):
    target = urlsplit(base)
    if hosted:
        if (
            target.scheme != "https"
            or not target.hostname
            or target.username is not None
            or target.path not in ("", "/")
            or target.query
            or target.fragment
        ):
            raise ValueError("Use an HTTPS origin for a hosted evaluation")
    elif target.scheme != "http" or target.hostname not in {
        "127.0.0.1",
        "localhost",
        "::1",
    }:
        raise ValueError("Use a dedicated loopback test server")
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    point = {"lat": 12.97, "lng": 77.59}

    def headers(actor):
        return {"Authorization": "Bearer " + actor["token"]}

    def check(response, code=200):
        if response.status_code != code:
            raise AssertionError(
                f"{response.request.method} {response.request.url.path} expected {code}, got {response.status_code}"
            )
        data = response.json()
        if code >= 400:
            assert set(data["error"]) == {"code", "message"}
        return data

    with httpx.Client(base_url=base, trust_env=False, timeout=12) as client:
        assert client.get("/docs").status_code == 200
        paths = check(client.get("/openapi.json"))["paths"]
        for path in [
            "orders",
            "orders/{id}",
            "orders/{id}/status",
            "orders/{id}/track",
            "eval/actors",
            "riders/{id}/location",
            "riders/{id}/offers",
            "riders/{id}/offers/{offerId}/accept",
            "payments/webhook",
            "support/ask",
        ]:
            assert "/api/" + path in paths
        actors = check(
            client.post(
                "/api/eval/actors",
                json={
                    "near": point,
                    "riders": 2,
                    "restaurants": 1,
                    "customers": 2,
                    "rider_capacity": 1,
                },
            )
        )
        near, far = actors["riders"]
        buyer, other = actors["customers"]
        shop = actors["restaurants"][0]
        assert set(near) == {"id", "token", "capacity"} and near["capacity"] == 1
        assert set(shop) == set(buyer) == {"id", "token"}

        def riders(r):
            return "/api/riders/" + r["id"]

        def move(r, lat):
            return check(
                client.post(
                    riders(r) + "/location",
                    headers=headers(r),
                    json={**point, "lat": lat},
                )
            )

        move(near, 12.971)
        move(far, 12.99)
        key = uuid4().hex

        def order(who, amount=640):
            return client.post(
                "/api/orders",
                headers={**headers(who), "Idempotency-Key": key},
                json={
                    "restaurant_id": shop["id"],
                    "total": amount,
                    "dropoff": {**point, "lat": 13.0},
                },
            )

        check(order(near), 403)
        with ThreadPoolExecutor(8) as pool:
            copies = list(pool.map(order, [buyer] * 8))
        assert sorted(c.status_code for c in copies) == [200] * 7 + [201]
        assert len({c.json()["id"] for c in copies}) == 1
        oid = copies[0].json()["id"]
        check(order(buyer, 641), 409)
        path = "/api/orders/" + oid
        check(client.get(path), 401)
        check(client.get(path, headers=headers(other)), 403)
        check(client.get(path + "/track", headers=headers(other)), 403)

        def transition(actor, status, code=200):
            return check(
                client.post(
                    path + "/status", json={"status": status}, headers=headers(actor)
                ),
                code,
            )

        transition(shop, "ACCEPTED", 409)
        transition(shop, "READY", 409)
        print(
            "PASS  schema, actor shapes, ownership, concurrent idempotency and payment gate"
        )
        event = {
            "type": "payment.succeeded",
            "id": uuid4().hex,
            "data": {"order_id": oid, "amount": 640},
        }
        raw = json.dumps(event, indent=2).encode()

        def webhook(code, age=0, extra=b""):
            stamp = str(int(time.time()) - age)
            secret = b"whsec_aiopen_r2_test"
            if not hosted:
                secret = os.environ.get(
                    "WEBHOOK_SECRET", "whsec_aiopen_r2_test"
                ).encode()
            sig = hmac.new(
                secret, stamp.encode() + b"." + raw, hashlib.sha256
            ).hexdigest()
            check(
                client.post(
                    "/api/payments/webhook",
                    content=raw + extra,
                    headers={
                        "Content-Type": "application/json",
                        "X-Signature": f"t={stamp},v1={sig}",
                    },
                ),
                code,
            )

        webhook(401, extra=b" ")
        webhook(401, age=600)
        webhook(200)
        webhook(409)
        transition(shop, "ACCEPTED")
        transition(shop, "READY")
        print(
            "PASS  raw payment bytes, timestamp, replay and legal restaurant transitions"
        )

        def inbox(r):
            return check(client.get(riders(r) + "/offers", headers=headers(r)))[
                "offers"
            ]

        for _ in range(100):
            offers = inbox(near)
            if offers:
                break
            time.sleep(0.05)
        assert len(offers) == 1 and set(offers[0]) == {"order_id", "offer_id"}
        assert offers[0]["order_id"] == oid and not inbox(far)
        claim = riders(near) + "/offers/" + offers[0]["offer_id"] + "/accept"
        check(client.post(claim, headers=headers(far)), 403)
        barrier = Barrier(8)

        def compete(_):
            barrier.wait(timeout=6)
            return client.post(claim, headers=headers(near)).status_code

        with ThreadPoolExecutor(8) as pool:
            assert sorted(pool.map(compete, range(8))) == [200] + [409] * 7
        transition(near, "DELIVERED", 409)
        transition(near, "PICKED_UP")
        print(
            "PASS  nearest rider, exact offers contract and one winner across eight concurrent claims"
        )
        with client.stream("GET", path + "/track", headers=headers(buyer)) as stream:
            assert stream.headers["content-type"].startswith("text/event-stream")
            frames = (
                json.loads(line[5:])
                for line in stream.iter_lines()
                if line.startswith("data:")
            )
            first = next(frames)
            move(near, 12.999)
            second = next(frames)
            assert (
                second["location"]["lat"] == 12.999
                and 0 < second["eta_seconds"] < first["eta_seconds"]
            )
            for q in ["Where is my order?", "Why is it late?"]:
                result = check(
                    client.post(
                        "/api/support/ask",
                        headers=headers(buyer),
                        json={"question": q, "order_id": oid},
                    )
                )
                assert (
                    result["status"] == "PICKED_UP" and "PICKED_UP" in result["answer"]
                )
                assert result["eta_seconds"] == second["eta_seconds"]
                print(
                    f"      {q}  planner={result['planner']}  tools={result['tools']}"
                )
                if "late" in q:
                    assert "classify_delay" in result["tools"]
            transition(near, "DELIVERED")
            assert next(frames)["status"] == "DELIVERED"
        final = check(client.get(path, headers=headers(buyer)))
        assert (final["id"], final["status"], final["total"], final["rider_id"]) == (
            oid,
            "DELIVERED",
            640,
            near["id"],
        )
        print("PASS  live GPS, ETA, grounded support and confirmed delivery")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url")
    parser.add_argument(
        "--hosted",
        action="store_true",
        help="Use a dedicated HTTPS evaluation origin and the public test webhook key",
    )
    args = parser.parse_args()
    verify(args.base_url, hosted=args.hosted)
