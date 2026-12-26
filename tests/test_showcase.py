"""The public demonstration must never reserve a slot on the evaluation fleet."""

import json
import time

from scripts.simulate import auth
from tests.helpers import World


def test_isolated_showcase(api):
    evaluator = World(api, 1, 1)
    private = evaluator.create().raise_for_status().json()["id"]
    base = str(api.base_url).split("/api")[0]
    cold = api.post(base + "/lab/orders", json={"shop": 0, "place": 0})
    assert cold.status_code == 503 and cold.json()["error"]["code"] == "WARMING"
    assert cold.headers["Retry-After"] == "1"
    state = api.get(base + "/lab/state", timeout=28).raise_for_status()
    assert private not in state.text and '"token"' not in state.text
    assert api.get(base + "/private/snapshot").status_code == 404
    assert (
        api.post(
            base + "/lab/orders/" + private + "/ask",
            json={"question": "Where is my order?"},
        ).status_code
        == 404
    )
    assert (
        api.post(base + "/lab/orders", json={"shop": 15, "place": -1}).status_code
        == 422
    )
    assert state.json()["totals"]["online"] == 12
    created = (
        api.post(
            base + "/lab/orders",
            json={"shop": 2, "place": 1, "instant": True},
            timeout=12,
        )
        .raise_for_status()
        .json()
    )
    oid = created["id"]
    assert (
        api.get("/orders/" + oid, headers=auth(evaluator.customer)).status_code == 404
    )
    for _ in range(60):
        city = api.get(base + "/lab/state").raise_for_status().json()
        order = next(o for o in city["orders"] if o["id"] == oid)
        if order["claims"]:
            break
        time.sleep(0.15)
    assert sorted(order["claims"]) == [200, 409]
    assert not evaluator.offers(evaluator.riders[0])
    url = base + "/lab/orders/" + oid
    with api.stream("GET", url + "/track") as stream:
        stream.raise_for_status()
        frame = next(
            json.loads(line[5:])
            for line in stream.iter_lines()
            if line.startswith("data:")
        )
        assert frame["paid"] and frame["rider_id"] == order["rider"]
    answer = (
        api.post(url + "/ask", json={"question": "Why is it late?"})
        .raise_for_status()
        .json()
    )
    assert answer["order_id"] == oid and "classify_delay" in answer["tools"]
    assert (
        api.get("/orders/" + private, headers=auth(evaluator.customer)).json()["status"]
        == "PLACED"
    )
