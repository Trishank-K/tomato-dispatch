import json
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from scripts.simulate import auth, signed


def race(n, call):
    with ThreadPoolExecutor(n) as pool:
        return list(pool.map(lambda _: call(), range(n)))


class World:
    def __init__(self, api, count=2, capacity=2):
        self.api = api
        seeded = (
            api.post(
                "/eval/actors",
                json={
                    "near": {"lat": 12, "lng": 77},
                    "riders": count,
                    "restaurants": 2,
                    "customers": 2,
                    "rider_capacity": capacity,
                },
            )
            .raise_for_status()
            .json()
        )
        self.riders = seeded["riders"]
        self.customer, self.stranger = seeded["customers"]
        self.shop, self.other = seeded["restaurants"]

    def create(self, key=None, amount=300):
        return self.api.post(
            "/orders",
            headers={**auth(self.customer), "Idempotency-Key": key or uuid4().hex},
            json={
                "restaurant_id": self.shop["id"],
                "total": amount,
                "dropoff": {"lat": 12.02, "lng": 77},
            },
        )

    def change(self, oid, status, who=None):
        return self.api.post(
            f"/orders/{oid}/status",
            headers=auth(who or self.shop),
            json={"status": status},
        )

    def payment(self, oid, amount=300):
        return json.dumps(
            {
                "id": uuid4().hex,
                "type": "payment.succeeded",
                "data": {"order_id": oid, "amount": amount},
            },
            indent=2,
        ).encode()

    def pay(self, body, headers=None):
        return self.api.post(
            "/payments/webhook", content=body, headers=headers or signed(body)
        )

    def ready(self):
        oid = self.create().raise_for_status().json()["id"]
        self.pay(self.payment(oid)).raise_for_status()
        self.change(oid, "ACCEPTED").raise_for_status()
        self.change(oid, "READY").raise_for_status()
        return oid

    def move(self, r, lat):
        return self.api.post(
            f"/riders/{r['id']}/location", json={"lat": lat, "lng": 77}, headers=auth(r)
        )

    def offers(self, r):
        return (
            self.api.get(f"/riders/{r['id']}/offers?timing=true", headers=auth(r))
            .raise_for_status()
            .json()["offers"]
        )

    def wait(self, r, n=1):
        for _ in range(80):
            data = self.offers(r)
            if len(data) == n:
                return data
            time.sleep(0.05)
        pytest.fail(f"Expected {n} offers. Last received {data}")

    def accept(self, r, offer):
        return self.api.post(
            f"/riders/{r['id']}/offers/{offer['offer_id']}/accept", headers=auth(r)
        )

    def ask(self, oid, q="why is it late?", who=None):
        return self.api.post(
            "/support/ask",
            json={"order_id": oid, "question": q},
            headers=auth(who or self.customer),
        )
