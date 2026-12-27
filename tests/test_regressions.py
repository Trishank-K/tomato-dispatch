"""Scheduling, operator and recovery regressions from the final review."""

import threading
import time

import pytest

from scripts.simulate import auth
from tests.helpers import World
from tests.test_dispatch import admin
from tomato import db as store
from tomato import dispatch, live
from tomato.db import connection, transaction


@pytest.fixture
def tick(monkeypatch):
    step = dispatch.step
    monkeypatch.setattr(dispatch, "step", lambda: False)
    return step


def test_dispatch_wakeup_follows_commit(api, tick, monkeypatch):
    # Observe the producer without racing the background consumer.
    wake = threading.Event()
    monkeypatch.setattr(store, "dispatch_ready", wake)
    w = World(api, 0)
    oid = w.ready()
    assert wake.is_set()
    wake.clear()
    assert tick()  # No riders. The job is now sleeping.
    with pytest.raises(RuntimeError), transaction() as db:
        db.execute("DELETE FROM jobs WHERE order_id=?", (oid,))
        store.enqueue(db, oid, time.time())
        assert not wake.is_set()
        raise RuntimeError("abort")
    assert not wake.is_set()
    with transaction() as db:
        db.execute("UPDATE jobs SET due=due+30")
    rider = World(api, 1).riders[0]
    assert wake.is_set()
    assert tick() and w.offers(rider)[0]["order_id"] == oid


def test_release_during_matching(api, tick, monkeypatch):
    w = World(api, 1, 1)
    rider = w.riders[0]
    original = w.ready()
    tick()
    w.accept(rider, w.offers(rider)[0]).raise_for_status()
    w.change(original, "PICKED_UP", rider).raise_for_status()
    waiting = w.ready()
    nearest = dispatch.nearest

    def release(*args):
        assert nearest(*args) is None
        w.change(original, "DELIVERED", rider).raise_for_status()

    with monkeypatch.context() as ctx:
        ctx.setattr(dispatch, "nearest", release)
        tick()
    w.ready()
    tick()
    assert w.offers(rider)[0]["order_id"] == waiting


def test_local_wakes_and_new_supply(api, tick):
    w = World(api, 0)
    waiting = w.ready()
    tick()
    with transaction() as db:
        db.execute("UPDATE jobs SET due=due+10")
    remote = api.post(
        "/eval/actors", json={"riders": 1, "near": {"lat": 13, "lng": 77}}
    ).json()["riders"][0]
    assert not tick()
    w.move(remote, 12).raise_for_status()
    second = w.ready()
    tick()
    assert w.offers(remote)[0]["order_id"] == waiting
    w.change(waiting, "CANCELLED").raise_for_status()
    w.move(remote, 13).raise_for_status()
    tick()
    local = World(api, 1, 1).riders[0]
    w.ready()
    tick()
    assert w.offers(local)[0]["order_id"] == second
    metrics = api.get("/admin/metrics", headers=auth(admin())).json()
    assert metrics["first_offer_samples"] == 2
    assert metrics["first_offer_p95_seconds"] >= 0 and metrics["match_attempts"] >= 2


def test_recovery_evidence(api, tick):
    w = World(api, 2, 1)
    owner, backup = w.riders
    w.move(backup, 12.01)
    oid = w.ready()
    tick()
    w.accept(owner, w.offers(owner)[0]).raise_for_status()
    with transaction() as db:
        db.execute("UPDATE fixes SET seen=seen-125 WHERE rider=?", (owner["id"],))
        db.execute("UPDATE orders SET assigned=assigned-125,changed=changed-126")
    dispatch.recover()
    ops = auth(admin())
    for reason in ["RIDER_REASSIGNMENT", "AWAITING_REPLACEMENT"]:
        answer = w.ask(oid).json()
        assert (
            answer["delay_reason"] == reason
            and "previous rider" in answer["answer"].lower()
        )
        assert "assigned yet" not in answer["answer"]
        assert api.get("/admin/delays", headers=ops).json()["counts"] == {reason: 1}
        if reason == "RIDER_REASSIGNMENT":
            assert api.get("/admin/board", headers=ops).json()["events"][0][
                "reassignment"
            ]
            tick()
    w.accept(backup, w.offers(backup)[0]).raise_for_status()
    assert w.ask(oid).json()["delay_reason"] == "NO_SIGNAL"


def test_quarantine_evidence(api, tick, monkeypatch):
    w = World(api, 1)
    oid = w.ready()

    def broken(*args):
        raise ValueError("local fault")

    monkeypatch.setattr(dispatch, "nearest", broken)
    monkeypatch.setattr(dispatch, "MAX_FAILURES", 1)
    tick()
    assert w.ask(oid).json()["delay_reason"] == "DISPATCH_FAILURE"
    assert api.get("/admin/delays", headers=auth(admin())).json()["counts"] == {
        "DISPATCH_FAILURE": 1
    }


def test_revoke_live_identity(api, tick):
    w = World(api, 1)
    oid = w.ready()
    headers = auth(w.customer)
    with api.stream("GET", f"/orders/{oid}/track", headers=headers) as stream:
        frames = stream.iter_lines()
        assert next(frames).startswith("id:")
        assert next(frames).startswith("data:")
        api.post("/auth/renew", headers=headers).raise_for_status()
        assert not any(row.startswith("data:") for row in frames)
    for _ in range(100):
        if not live.stats()["streams"]:
            break
        time.sleep(0.01)
    assert live.stats()["streams"] == 0


def test_due_retry_cannot_overtake_unattempted_job(api, tick):
    w = World(api, 0)
    first = w.ready()
    second = w.ready()
    tick()
    with transaction() as db:
        db.execute("UPDATE jobs SET due=0 WHERE order_id=?", (second,))
        db.execute("UPDATE jobs SET due=1 WHERE order_id=?", (first,))
    tick()
    assert (
        connection()
        .execute("SELECT match_attempts FROM orders WHERE id=?", (second,))
        .fetchone()[0]
        == 1
    )


def test_full_rider_gps_does_not_wake_waiters(api, tick):
    w = World(api, 1, 1)
    rider = w.riders[0]
    first = w.ready()
    tick()
    second = w.ready()
    tick()
    with transaction() as db:
        db.execute("UPDATE jobs SET due=due+30 WHERE waiting=1")
    for accepted, lat in enumerate((12.002, 12.004)):
        if accepted:
            w.accept(rider, w.wait(rider)[0]).raise_for_status()
        w.move(rider, lat).raise_for_status()
        assert not tick()
        assert (
            connection()
            .execute("SELECT waiting FROM jobs WHERE order_id=?", (second,))
            .fetchone()[0]
        )
    w.change(first, "CANCELLED").raise_for_status()
    tick()
    assert w.wait(rider)[0]["order_id"] == second
