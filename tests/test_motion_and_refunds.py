import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from scripts.simulate import auth, signed
from tests.helpers import World, race
from tests.test_dispatch import admin
from tomato.db import initialize, transaction
from tomato.routing import estimate_speed


def test_sequence_does_not_refresh_stale_gps_or_allow_downgrade(api):
    w = World(api, 1)
    rider = w.riders[0]

    def send(lat, **fields):
        return api.post(
            f"/riders/{rider['id']}/location",
            headers=auth(rider),
            json={"lat": lat, "lng": 77, **fields},
        )

    send(12, seq=0).raise_for_status()
    send(12.01, seq=2).raise_for_status()
    with transaction() as db:
        db.execute("UPDATE fixes SET seen=seen-61")
        before = db.execute("SELECT * FROM fixes").fetchone()[:]
    initialize()
    for fields in ({"seq": 1}, {"seq": 2}, {}, {"timestamp": 9999999999999}):
        res = send(13, **fields)
        assert (
            res.status_code == 409 and res.json()["error"]["code"] == "STALE_LOCATION"
        )
    for invalid in (True, -1, 2**63, "3"):
        assert send(13, seq=invalid).status_code == 422
    with transaction(False) as db:
        assert db.execute("SELECT * FROM fixes").fetchone()[:] == before
        assert db.execute("SELECT min_lat FROM geo").fetchone()[0] == pytest.approx(
            12.01
        )
    assert api.get("/admin/metrics", headers=auth(admin())).json()["online"] == 0
    assert (
        sorted(r.status_code for r in race(5, lambda: send(12.02, seq=3)))
        == [200] + [409] * 4
    )


def test_speed_updates_route_support_and_board_then_resets(api):
    w = World(api, 1)
    rider = w.riders[0]
    oid = w.ready()
    w.accept(rider, w.wait(rider)[0]).raise_for_status()

    def eta():
        route = api.get(f"/riders/{rider['id']}/route", headers=auth(rider)).json()
        return route["stops"][-1]["eta_seconds"]

    baseline = eta()
    with transaction() as db:
        db.execute("UPDATE fixes SET seen=seen-5")
    w.move(rider, 12.0001).raise_for_status()  # ~8 km/h
    slower = eta()
    assert slower > baseline + 50
    assert w.ask(oid).json()["eta_seconds"] == slower
    board = api.get("/admin/board", headers=auth(admin())).json()
    assert board["orders"][0]["eta"] == slower
    with transaction() as db:
        db.execute("UPDATE fixes SET seen=seen-61")
    w.move(rider, 12).raise_for_status()
    assert eta() == baseline


def test_speed_filter_rejects_noise_bursts_and_jumps():
    prior = {"lat": 12, "lng": 77, "seen": 100, "speed_kmh": 20}
    for lat, seen in [(12.00001, 105), (12.0001, 101), (13, 105)]:
        assert estimate_speed(prior, lat, 77, seen) == 20
    assert estimate_speed(prior, 12.0008, 77, 105) == pytest.approx(27.5)


@pytest.mark.parametrize("winner", ["payment", "cancel", "race"])
def test_refund_exactly_once_for_either_commit_order(api, winner):
    w = World(api, 0)
    oid = w.create().json()["id"]
    body = w.payment(oid)
    ops = auth(admin())

    def pending():
        return (
            api.get("/admin/refunds", headers=ops).raise_for_status().json()["refunds"]
        )

    def cancel():
        w.change(oid, "CANCELLED", w.customer).raise_for_status()

    if winner == "race":
        gate = Barrier(2)

        def payment():
            gate.wait()
            return w.pay(body)

        with ThreadPoolExecutor(2) as pool:
            future = pool.submit(payment)
            gate.wait()
            cancel()
            result = future.result()
    elif winner == "payment":
        result = w.pay(body)
        assert result.status_code == 200 and not pending()
        cancel()
    else:
        cancel()
        assert w.pay(body, signed(body, "wrong")).status_code == 401
        assert w.pay(w.payment(oid, 301)).status_code == 409
        assert not pending()
        result = w.pay(body)
        assert result.status_code == 409
    assert result.status_code in (200, 409)
    order = api.get("/orders/" + oid, headers=auth(w.customer)).json()
    assert order["status"] == "CANCELLED" and order["paid"] == (
        result.status_code == 200
    )
    assert w.pay(body).json()["error"]["code"] == "REPLAY"
    assert w.pay(w.payment(oid)).status_code == 409
    initialize()
    [refund] = pending()
    assert refund["order_id"] == oid and refund["amount"] == 300
    assert refund["payment_event"] == json.loads(body)["id"]
    path = f"/admin/refunds/{oid}/resolve"
    receipt = {"reference": "provider-42"}
    assert api.get("/admin/refunds", headers=auth(w.customer)).status_code == 403
    assert api.post(path, headers=auth(w.customer), json=receipt).status_code == 403
    for _ in range(2):
        api.post(path, headers=ops, json=receipt).raise_for_status()
    assert api.post(path, headers=ops, json={"reference": "changed"}).status_code == 409
    assert w.pay(body).status_code == 409 and not pending()


def test_prometheus_authenticated_bounded_snapshot(api):
    w = World(api, 1)
    ops = auth(admin())
    path = "/admin/metrics/prometheus"
    assert api.get(path).status_code == 401
    assert api.get(path, headers=auth(w.customer)).status_code == 403
    assert "tomato_first_offer_p95_seconds" not in api.get(path, headers=ops).text
    oid = w.ready()
    w.wait(w.riders[0])
    w.change(oid, "CANCELLED").raise_for_status()
    result = api.get(path, headers=ops).raise_for_status()
    assert result.headers["content-type"] == "text/plain; version=0.0.4; charset=utf-8"
    assert (
        result.text.endswith("\n")
        and oid not in result.text
        and w.riders[0]["id"] not in result.text
    )
    values = {}
    for line in result.text.splitlines():
        if line.startswith("#"):
            continue
        name, sample = line.split()
        assert name.startswith("tomato_") and name not in values
        assert f"# TYPE {name} gauge\n" in result.text
        values[name] = float(sample)
    assert values["tomato_pending_refunds"] == values["tomato_online"] == 1
    assert values["tomato_first_offer_p95_seconds"] >= 0
    assert values["tomato_pending"] == values["tomato_queue"] == 0
