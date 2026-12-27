import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from scripts.simulate import auth
from tests.helpers import World
from tomato import live, orders


def inbox(rider):
    return f"/riders/{rider['id']}/offers"


def test_wait_optional_bounded_and_owned(api):
    w = World(api, 1)
    rider = w.riders[0]
    path = inbox(rider)
    headers = auth(rider)
    assert api.get(path, headers=headers).json() == {"offers": []}
    assert api.get(path + "?wait=5", headers=auth(w.customer)).status_code == 403
    for value in ("-1", "11", "nan"):
        assert api.get(path + "?wait=" + value, headers=headers).status_code == 422
    start = time.monotonic()
    assert api.get(path + "?wait=1", headers=headers).json() == {"offers": []}
    assert time.monotonic() - start >= 0.95
    assert not live._inboxes


def test_offer_committed_between_read_and_sleep(api, monkeypatch):
    w = World(api, 1)
    rider = w.riders[0]
    path = inbox(rider)
    read = orders.offers
    empty = threading.Event()
    release = threading.Event()

    def pause(*args):
        result = read(*args)
        if not empty.is_set():
            assert result == {"offers": []}
            empty.set()
            assert release.wait(4)
        return result

    monkeypatch.setattr(orders, "offers", pause)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(api.get, path + "?wait=5", headers=auth(rider))
        try:
            assert empty.wait(2)
            oid = w.ready()
            offer = w.wait(rider)[0]
        finally:
            release.set()
        # Must beat the periodic cross-process refresh.
        assert future.result(timeout=1.5).json() == {
            "offers": [{"order_id": oid, "offer_id": offer["offer_id"]}]
        }
    assert not live._inboxes
    assert api.get(path + "?wait=5&timing=true", headers=auth(rider)).json()[
        "offers"
    ] == [offer]
    w.accept(rider, offer).raise_for_status()


def test_overlapping_waits_recheck_tokens_and_release_slots(api, monkeypatch):
    rider = World(api, 1).riders[0]
    path = inbox(rider)
    headers = auth(rider)
    read = orders.offers
    ready = threading.Barrier(3)

    def first_read(*args):
        result = read(*args)
        ready.wait(timeout=3)
        return result

    monkeypatch.setattr(orders, "offers", first_read)
    with ThreadPoolExecutor(2) as pool:
        waits = [
            pool.submit(api.get, path + "?wait=5", headers=headers) for _ in range(2)
        ]
        ready.wait(timeout=3)
        monkeypatch.setattr(orders, "offers", read)
        assert api.get(path + "?wait=5", headers=headers).status_code == 429
        assert api.get(path, headers=headers).json() == {"offers": []}
        api.post("/auth/renew", headers=headers).raise_for_status()
        live.notify_offer(rider["id"])
        assert all(f.result(timeout=3).status_code == 401 for f in waits)
    assert not live._inboxes


def test_external_commit_falls_back_to_database(api, monkeypatch):
    w = World(api, 1)
    rider = w.riders[0]
    path = inbox(rider) + "?wait=10"
    empty = threading.Event()
    read = orders.offers

    def observe(*args):
        result = read(*args)
        if not result["offers"]:
            empty.set()
        return result

    monkeypatch.setattr(orders, "offers", observe)
    monkeypatch.setattr(live, "notify_offer", lambda _: None)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(api.get, path, headers=auth(rider))
        assert empty.wait(2)
        oid = w.ready()
        assert future.result(timeout=4).json()["offers"][0]["order_id"] == oid
    assert not live._inboxes


def test_disconnect_releases_wait_before_deadline(api):
    rider = World(api, 1).riders[0]
    with pytest.raises(httpx.ReadTimeout):
        api.get(inbox(rider) + "?wait=10", headers=auth(rider), timeout=0.25)
    assert rider["id"] in live._inboxes
    for _ in range(80):
        if not live._inboxes:
            return
        time.sleep(0.05)
    pytest.fail("Disconnected rider left a pending wait")
