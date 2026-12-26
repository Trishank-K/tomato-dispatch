"""Regression for starvation of a separate neighborhood at evaluation scale."""

import time

import jwt
from fastapi import Response

from tomato import db, dispatch, orders
from tomato.models import Change, Create, Payment, Point
from tomato.security import actor, key


def test_incompatible_backlog(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "city.sqlite"))
    monkeypatch.setenv("JWT_SECRET", "local-test-" * 5)
    monkeypatch.setenv("ENABLE_EVAL", "true")
    db.initialize()

    def seed(role, lat=12):
        with db.transaction() as c:
            r = actor(c, role, lat, 77, 2 if role == "rider" else 0, evaluation=True)
            return jwt.decode(r["token"], key(), algorithms=["HS256"])

    buyer = seed("customer")

    def ready(shop, lat, i):
        order = Create(
            restaurant_id=shop["sub"], total=500, dropoff=Point(lat=lat, lng=77)
        )
        oid = orders.create_order(order, buyer, Response(), str(i))["id"]
        orders.record_payment(
            Payment(
                id=str(i),
                type="payment.succeeded",
                data={"order_id": oid, "amount": 500},
            ),
            int(time.time()),
        )
        for status in ["ACCEPTED", "READY"]:
            orders.transition(oid, Change(status=status), shop)
        return oid

    try:
        for i in range(99):
            lat = 12 + i * 0.00001
            shop = seed("restaurant", lat)
            rider = seed("rider", lat)
            oid = ready(shop, 12.035, i)
            assert dispatch.step()
            rid = rider["sub"]
            offer = orders.offers(rid, rider)["offers"][0]
            assert orders.accept(rid, offer["offer_id"], rider)["id"] == oid
        far = seed("restaurant", 12.13)
        free = seed("rider", 12.13)
        for i in range(99, 299):
            ready(shop, 11.965, i)
        last = ready(far, 12.14, 299)
        # Every due job gets one turn before a no-match can run again.
        for _ in range(201):
            assert dispatch.step()
        assert orders.offers(free["sub"], free)["offers"][0]["order_id"] == last
        c = db.connection()
        attempts, maximum = c.execute(
            "SELECT sum(match_attempts),max(first_attempt-ready_at) FROM orders"
        ).fetchone()
        print(f"300 orders, {attempts} attempts, max first attempt {maximum:.3f}s")
        assert attempts == 300 and maximum < 5
    finally:
        db.close_connection()
