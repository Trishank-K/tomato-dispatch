import ast
import sqlite3
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import jwt

from scripts.simulate import auth
from tests.helpers import World, race
from tomato import live, tracking
from tomato.db import close_connection, connection, initialize, transaction
from tomato.security import actor, key


def test_menu_freezes_prices_and_prevents_self_quoting(api, monkeypatch):
    w = World(api)
    path = f"/restaurants/{w.shop['id']}/menu"

    def publish(price):
        api.put(
            path, headers=auth(w.shop), json={"prices": {"Dosa": price}}
        ).raise_for_status()

    def buy(key, **values):
        return api.post(
            "/orders",
            headers={**auth(w.customer), "Idempotency-Key": key},
            json={"restaurant_id": w.shop["id"], **values},
        )

    assert (
        api.put(path, headers=auth(w.other), json={"prices": {"Dosa": 1}}).status_code
        == 403
    )
    monkeypatch.setenv("ENABLE_EVAL", "false")
    assert buy("t", total=1).status_code == 422
    publish(500)
    assert api.get(path, headers=auth(w.customer)).json() == {"prices": {"Dosa": 500}}
    items = [{"name": "Dosa", "quantity": 2}]
    assert buy("x", total=1).status_code == 422
    assert buy("y", items=items, total=1).status_code == 409
    assert buy("z", items=[{**items[0], "price": 1}]).status_code == 409
    original = buy("k", items=items).raise_for_status().json()
    publish(600)
    assert original["total"] == 1000 and original["items"][0]["price"] == 500
    assert buy("k", items=items).json() == original
    assert buy("k2", items=items).json()["total"] == 1200
    w.pay(w.payment(original["id"], 1000)).raise_for_status()


def test_identity_lifecycle_and_cli_validation(api):
    w = World(api)
    oid = w.create().json()["id"]
    path = "/orders/" + oid
    answers = race(4, lambda: api.post("/auth/renew", headers=auth(w.customer)))
    assert sorted(r.status_code for r in answers) == [200, 401, 401, 401]
    latest = next(r.json() for r in answers if r.status_code == 200)
    assert latest["id"] == w.customer["id"]
    assert api.get(path, headers=auth(w.customer)).status_code == 401
    assert api.get(path, headers=auth(latest)).status_code == 200
    claims = jwt.decode(latest["token"], key(), algorithms=["HS256"])
    claims["exp"] = int(time.time()) - 1
    expired = {"token": jwt.encode(claims, key(), algorithm="HS256")}
    assert api.post("/auth/renew", headers=auth(expired)).status_code == 401

    def cli(*args):
        return subprocess.run(
            [sys.executable, "-m", "tomato.security", *args],
            capture_output=True,
            check=False,
            text=True,
            timeout=15,
        )

    assert cli("restaurant", "--lat", "nan").returncode != 0
    assert cli("--revoke", latest["id"]).returncode == 0
    assert api.get(path, headers=auth(latest)).status_code == 401
    restored = ast.literal_eval(cli("--renew", latest["id"]).stdout)
    assert api.get(path, headers=auth(restored)).status_code == 200


def test_shared_stream_limits_and_cleanup(api, monkeypatch):
    w = World(api, 1)
    r = w.riders[0]
    oid = w.ready()
    w.accept(r, w.wait(r)[0]).raise_for_status()
    calls = []
    orig = tracking.plan

    def count(*args):
        calls.append(True)
        return orig(*args)

    monkeypatch.setattr(tracking, "plan", count)
    monkeypatch.setattr(live, "MAX_USER", 2)
    path = f"/orders/{oid}/track"
    with ExitStack() as connections:

        def open_stream():
            res = connections.enter_context(
                api.stream("GET", path, headers=auth(w.customer))
            )
            res.raise_for_status()
            return (line for line in res.iter_lines() if line.startswith("data:"))

        streams = [open_stream() for _ in range(2)]
        assert next(streams[0]) == next(streams[1])
        assert len(calls) == 1
        assert api.get(path, headers=auth(w.customer)).status_code == 429
        w.move(r, 12.013).raise_for_status()
        assert all("12.013" in next(stream) for stream in streams)
        assert len(calls) == 2
    for _ in range(100):
        if live.stats()["streams"] == 0:
            break
        time.sleep(0.05)
    assert live.stats() == {"streams": 0, "tracked_orders": 0}


def test_intent_paraphrases_and_unknown(api):
    w = World(api, 0)
    oid = w.ready()
    with transaction() as db:
        db.execute("UPDATE orders SET changed=changed-61")
    for q in [
        "How late is my order?",
        "Is my order delayed?",
        "What is delaying my order?",
        "What is the delay on my order?",
        "I am still waiting",
        "My ETA has been missed",
    ]:
        assert w.ask(oid, q).json()["delay_reason"] == "DISPATCH"
    assert (
        w.ask(oid, "Where is my order and why is it late?").json()["intent"] == "both"
    )
    unknown = w.ask(oid, "Can you change my address?").json()
    assert unknown["intent"] == "unknown" and unknown["tools"] == ["get_order"]


def test_wire_contract_and_retention(api):
    w = World(api, 1)
    oid = w.ready()
    r = w.riders[0]
    offer = w.wait(r)[0]
    exact = api.get(f"/riders/{r['id']}/offers", headers=auth(r)).json()
    assert exact == {"offers": [{"offer_id": offer["offer_id"], "order_id": oid}]}
    event = w.payment(oid)
    assert (
        api.post(
            "/payments/webhook",
            content=event,
            headers={"Content-Type": "application/json"},
        ).status_code
        == 401
    )
    w.change(oid, "CANCELLED").raise_for_status()
    with transaction() as db:
        ops = actor(db, "admin", 12, 77)
        db.execute("UPDATE orders SET changed=changed-31*86400")
        assert not db.execute(
            "SELECT 1 FROM events WHERE occurred_at IS NULL"
        ).fetchone()
    result = api.post("/admin/maintenance/prune", headers=auth(ops)).json()
    assert result["offers"] == 1 and result["events"] == 4
    with transaction(False) as db:
        assert db.execute("SELECT status FROM events").fetchall()[0][0] == "CANCELLED"
        assert db.execute("SELECT count(*) FROM payments").fetchone()[0] == 1


def test_unversioned_upgrade(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite"
    monkeypatch.setenv("DATABASE_PATH", str(path))
    old = sqlite3.connect(path)
    old.executescript(Path("tomato/schema.sql").read_text())
    old.execute("INSERT INTO actors VALUES('customer','customer',0,12,77)")
    old.commit()
    old.close()
    try:
        initialize()
        initialize()
        assert connection().execute("PRAGMA user_version").fetchone()[0] == 2
        assert (
            connection()
            .execute("SELECT generation FROM actors WHERE id='customer'")
            .fetchone()[0]
            == 0
        )
        assert not connection().execute("PRAGMA foreign_key_check").fetchall()
    finally:
        close_connection()


def test_v1_upgrade_preserves_deadlines(tmp_path, monkeypatch):
    path = tmp_path / "v1.sqlite"
    monkeypatch.setenv("DATABASE_PATH", str(path))
    old = sqlite3.connect(path)
    for name in ["schema.sql", "001.sql"]:
        old.executescript(Path("tomato", name).read_text())
    old.executescript("""
        PRAGMA user_version=1;
        INSERT INTO actors(id,role,capacity,lat,lng) VALUES ('c','customer',0,12,77),('s','restaurant',0,12,77),('r','rider',1,12,77);
        INSERT INTO orders(id,customer,restaurant,idem,payload,total,paid,lat,lng,status,created,changed)
        VALUES ('o','c','s','k','{}',10,100,12,77,'READY',100,200);
        INSERT INTO jobs(order_id,due) VALUES ('o',230);
        INSERT INTO offers VALUES ('f','o','r',230,'PENDING');
    """)
    old.close()
    try:
        initialize()
        initialize()
        db = connection()
        assert db.execute("SELECT due,misses FROM jobs").fetchone()[:] == (230, 0)
        assert db.execute("SELECT expires,state FROM offers").fetchone()[:] == (
            230,
            "PENDING",
        )
        assert db.execute("SELECT ready_at,match_attempts FROM orders").fetchone()[
            :
        ] == (200, 0)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        close_connection()
