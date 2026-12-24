import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from scripts.simulate import auth
from tests.helpers import World
from tomato import dispatch
from tomato.db import transaction
from tomato.security import actor


@pytest.fixture
def tick(monkeypatch):
    # Control scheduling while keeping all reads and writes on the public API.
    step = dispatch.step
    monkeypatch.setattr(dispatch, "step", lambda: False)
    return step


def admin():
    with transaction() as db:
        return actor(db, "admin", 12, 77)


def test_simultaneous_expiration_rotates_both_riders(api, tick):
    w = World(api, 2, 1)
    a, b = w.riders
    w.move(b, 12.01).raise_for_status()
    first = w.ready()
    assert tick()
    second = w.ready()
    assert tick()
    old_a, old_b = w.offers(a)[0], w.offers(b)[0]
    assert old_a["order_id"] == first and old_b["order_id"] == second
    with transaction() as db:
        db.execute("UPDATE offers SET expires=expires-31")
        db.execute("UPDATE jobs SET due=due-31")
    assert tick() and tick()
    assert w.offers(a)[0]["order_id"] == second
    assert w.offers(b)[0]["order_id"] == first
    assert w.accept(a, old_a).status_code == 409
    assert w.accept(b, old_b).status_code == 409


def test_freed_slot_wakes_older_waiter(api, tick):
    w = World(api, 1, 1)
    r = w.riders[0]
    first = w.ready()
    tick()
    w.accept(r, w.offers(r)[0]).raise_for_status()
    w.change(first, "PICKED_UP", r).raise_for_status()
    waiting = w.ready()
    tick()
    w.change(first, "DELIVERED", r).raise_for_status()
    w.ready()
    tick()
    assert w.offers(r)[0]["order_id"] == waiting


def test_quarantine_and_admin_retry(api, tick):
    w = World(api, 1)
    ops = admin()
    bad = w.ready()
    good = w.ready()
    with transaction() as db:
        db.execute("UPDATE orders SET restaurant=? WHERE id=?", (w.other["id"], bad))
        db.execute("UPDATE actors SET lat=NULL WHERE id=?", (w.other["id"],))
    assert tick()
    assert tick()
    assert w.offers(w.riders[0])[0]["order_id"] == good
    for _ in range(dispatch.MAX_FAILURES - 1):
        with transaction() as db:
            db.execute("UPDATE jobs SET due=0 WHERE order_id=?", (bad,))
        tick()
    path = "/admin/dispatch/failures"
    assert api.get(path, headers=auth(ops)).json()["jobs"][0]["order_id"] == bad
    retry = path + "/" + bad + "/retry"
    assert api.post(retry, headers=auth(w.customer)).status_code == 403
    with transaction() as db:
        db.execute("UPDATE actors SET lat=12 WHERE id=?", (w.other["id"],))
    api.post(retry, headers=auth(ops)).raise_for_status()
    assert tick()
    assert len(w.offers(w.riders[0])) == 2


def test_offline_recovery_preserves_custody(api, tick):
    w = World(api, 2, 1)
    owner, backup = w.riders
    w.move(backup, 12.01).raise_for_status()
    oid = w.ready()
    tick()
    w.accept(owner, w.offers(owner)[0]).raise_for_status()

    def stale(r):
        with transaction() as db:
            db.execute("UPDATE fixes SET seen=seen-121 WHERE rider=?", (r["id"],))
            db.execute("UPDATE orders SET assigned=assigned-121 WHERE id=?", (oid,))
        dispatch.recover()

    stale(owner)
    tick()
    assert w.change(oid, "PICKED_UP", owner).status_code == 403
    w.accept(backup, w.offers(backup)[0]).raise_for_status()
    w.change(oid, "PICKED_UP", backup).raise_for_status()
    stale(backup)
    assert not tick()
    metrics = api.get("/admin/metrics", headers=auth(admin())).json()
    assert metrics["custody_alerts"][0]["order_id"] == oid
    w.change(oid, "DELIVERED", backup).raise_for_status()
    assert api.get("/orders/" + oid, headers=auth(backup)).status_code == 403


def test_cancellation_races_claim_and_revokes_access(api, tick):
    w = World(api, 1, 1)
    r = w.riders[0]
    for _ in range(4):
        oid = w.ready()
        tick()
        offer = w.offers(r)[0]
        gate = Barrier(2)

        def claim(gate=gate, offer=offer):
            gate.wait()
            return w.accept(r, offer)

        with ThreadPoolExecutor(2) as pool:
            result = pool.submit(claim)
            gate.wait()
            w.change(oid, "CANCELLED").raise_for_status()
            assert result.result().status_code in (200, 409)
        assert api.get("/orders/" + oid, headers=auth(r)).status_code == 403
        with transaction(False) as db:
            assert not db.execute("SELECT 1 FROM jobs").fetchone()
            assert not db.execute(
                "SELECT 1 FROM offers WHERE state IN ('ASSIGNED','PENDING')"
            ).fetchone()


def test_route_detour_and_local_surge(api, tick):
    w = World(api, 2, 2)
    a, b = w.riders
    w.move(b, 12.01).raise_for_status()
    first = w.ready()
    tick()
    assert w.offers(a)[0]["order_id"] == first
    second = w.ready()
    with transaction() as db:
        db.execute("UPDATE orders SET lat=11.96 WHERE id=?", (second,))
    tick()
    assert w.offers(b)[0]["order_id"] == second
    for oid in (first, second):
        w.change(oid, "CANCELLED").raise_for_status()
    for rider in w.riders:
        w.move(rider, 12.06).raise_for_status()
    remote = [w.ready() for _ in range(5)]
    with transaction() as db:
        db.execute("UPDATE actors SET lat=20 WHERE id=?", (w.other["id"],))
        db.execute("UPDATE orders SET restaurant=?", (w.other["id"],))
    for _ in remote:
        tick()
    w.ready()
    tick()
    assert not w.offers(a) and not w.offers(b)
    for _ in range(4):
        w.ready()
    tick()
    assert w.offers(a) or w.offers(b)


def test_antimeridian_and_deterministic_tie(api, tick):
    w = World(api, 2)
    with transaction() as db:
        db.execute("UPDATE actors SET lng=179.999 WHERE role='restaurant'")
    for r in w.riders:
        api.post(
            f"/riders/{r['id']}/location",
            headers=auth(r),
            json={"lat": 12, "lng": -179.999},
        ).raise_for_status()
    w.ready()
    tick()
    assert w.offers(min(w.riders, key=lambda r: r["id"]))


def test_crash_rolls_back_half_claim_and_restart_drains_backlog(api, tick):
    w = World(api, 1, 2)
    r = w.riders[0]
    oid = w.ready()
    tick()
    offer = w.offers(r)[0]
    code = """import os
from tomato.db import transaction
with transaction() as db:
    db.execute("UPDATE offers SET state='ASSIGNED' WHERE state='PENDING'")
    os._exit(17)
"""
    assert (
        subprocess.run([sys.executable, "-c", code], timeout=10, check=False).returncode
        == 17
    )
    assert w.accept(r, offer).json()["id"] == oid
    waiting = w.ready()
    step = "from tomato.dispatch import step; assert step()"
    subprocess.run([sys.executable, "-c", step], check=True, timeout=10)
    assert w.offers(r)[0]["order_id"] == waiting
