"""Accelerated service-layer volume run with the normal WAL durability settings."""

import argparse
import json
import math
import os
import platform
import secrets
import sqlite3
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import jwt
from fastapi import Response

from tomato import db, dispatch, orders
from tomato.models import Change, Create, LocationPing, Menu, Payment
from tomato.security import actor, key


def pct(values, p):
    return round(sorted(values)[math.ceil(p * len(values)) - 1] * 1000, 2)


def workload(n, wave):
    db.initialize()

    def seed(role, i):
        info = actor(
            conn,
            role,
            12.97 + 0.01 * math.sin(i),
            77.59 + 0.01 * math.cos(i),
            2 if role == "rider" else 0,
        )
        return jwt.decode(info["token"], key(), algorithms=["HS256"])

    with db.transaction() as conn:
        riders = {r["sub"]: r for r in (seed("rider", i) for i in range(100))}
        shops = [seed("restaurant", i) for i in range(10)]
        customers = [seed("customer", i) for i in range(1000)]
    for shop in shops:
        orders.replace_menu(shop["sub"], Menu(prices={"Dosa": 12000}), shop)
    latencies = []
    windows = []
    peak = 0
    pings = 0
    next_ping = start = checkpoint = time.monotonic()
    last = 0
    for offset in range(0, n, wave):
        if time.monotonic() >= next_ping:
            for i, (rid, user) in enumerate(riders.items()):
                angle = i + offset / 500
                orders.location(
                    rid,
                    LocationPing(
                        seq=offset,
                        lat=12.97 + 0.01 * math.sin(angle),
                        lng=77.59 + 0.01 * math.cos(angle),
                    ),
                    user,
                )
                pings += 1
            next_ping = time.monotonic() + 5
        pending = {}
        end = min(n, offset + wave)
        for i in range(offset, end):
            buyer, shop = customers[i % len(customers)], shops[i % len(shops)]
            body = Create(
                restaurant_id=shop["sub"],
                items=[{"name": "Dosa", "quantity": 1 + i % 3}],
            )
            order = orders.create_order(body, buyer, Response(), str(i))
            oid = order["id"]
            orders.record_payment(
                Payment(
                    id=str(i),
                    type="payment.succeeded",
                    data={"order_id": oid, "amount": order["total"]},
                ),
                int(time.time()),
            )
            orders.transition(oid, Change(status="ACCEPTED"), shop)
            pending[oid] = orders.transition(oid, Change(status="READY"), shop)[
                "updated_at"
            ]
        for _ in pending:
            assert dispatch.step(), "Missing due work"
        offers = conn.execute("SELECT * FROM offers WHERE state='PENDING'").fetchall()
        assert len(offers) == len(pending)
        counts = {}
        for offer in offers:
            oid, rid = offer["order_id"], offer["rider"]
            counts[rid] = counts.get(rid, 0) + 1
            assert counts[rid] <= 2
            latencies.append(offer["expires"] - db.OFFER_TTL - pending.pop(oid))
            claimed = orders.accept(rid, offer["id"], riders[rid])
            assert claimed["id"] == oid and claimed["rider_id"] == rid
        assert not pending
        peak = max(peak, *counts.values())
        for offer in offers:
            for status in ("PICKED_UP", "DELIVERED"):
                result = orders.transition(
                    offer["order_id"], Change(status=status), riders[offer["rider"]]
                )
                assert result["status"] == status
        if end - last >= 5000 or end == n:
            now = time.monotonic()
            windows.append(
                {
                    "completed": end,
                    "seconds": round(now - checkpoint, 3),
                    "p95_offer_ms": pct(latencies[last:], 0.95),
                }
            )
            print(windows[-1], flush=True)
            checkpoint, last = now, end

    elapsed = time.monotonic() - start

    def scalar(sql):
        return conn.execute(sql).fetchone()[0]

    checks = {
        "delivered": scalar(
            "SELECT count(*) FROM orders WHERE status='DELIVERED' AND paid IS NOT NULL"
        ),
        "payments": scalar("SELECT count(*) FROM payments"),
        "closed_offers": scalar("SELECT count(*) FROM offers WHERE state='CLOSED'"),
        "invalid_assignment_histories": scalar("""SELECT count(*) FROM orders o WHERE
             (SELECT count(*) FROM offers f WHERE f.order_id=o.id AND f.rider=o.rider)<>1 OR
             (SELECT count(*) FROM events e WHERE e.order_id=o.id AND e.status='READY' AND e.rider IS NOT NULL)<>1"""),
        "remaining_jobs": scalar("SELECT count(*) FROM jobs"),
        "dead_letters": scalar("SELECT count(*) FROM dead_letters"),
        "live_reservations": scalar(
            "SELECT count(*) FROM offers WHERE state IN ('PENDING','ASSIGNED')"
        ),
        "integrity": scalar("PRAGMA integrity_check"),
        "foreign_key_failures": len(
            conn.execute("PRAGMA foreign_key_check").fetchall()
        ),
    }
    assert checks["delivered"] == checks["payments"] == checks["closed_offers"] == n
    assert checks["integrity"] == "ok"
    assert all(
        checks[k] == 0
        for k in (
            "invalid_assignment_histories",
            "remaining_jobs",
            "dead_letters",
            "live_reservations",
            "foreign_key_failures",
        )
    )
    return {
        "mode": "service-layer, serial waves, no HTTP or travel delay",
        "python": platform.python_version(),
        "platform": platform.system(),
        "sqlite": sqlite3.sqlite_version,
        "orders": n,
        "wave": wave,
        "riders": len(riders),
        "elapsed_s": round(elapsed, 3),
        "orders_per_second": round(n / elapsed, 2),
        "location_writes": pings,
        "peak_load": peak,
        "offer_ms": {str(i): pct(latencies, i / 100) for i in (50, 95, 99, 100)},
        "database_bytes": scalar("PRAGMA page_count") * scalar("PRAGMA page_size"),
        "checks": checks,
        "windows": windows,
    }


def run(n, wave):
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.dict(
            os.environ,
            DATABASE_PATH=str(Path(tmp) / "volume.sqlite"),
            JWT_SECRET=secrets.token_urlsafe(48),
            ENABLE_EVAL="false",
        ),
    ):
        try:
            return workload(n, wave)
        finally:
            db.close_connection()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--orders", type=int, default=50000)
    cli.add_argument("--wave", type=int, choices=range(1, 51), default=25)
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    if args.orders < 1:
        cli.error("Need at least one order")
    report = json.dumps(run(args.orders, args.wave), indent=2)
    if args.output:
        args.output.parent.mkdir(exist_ok=True, parents=True)
        args.output.write_text(report + "\n", encoding="utf-8")
    print(report)
