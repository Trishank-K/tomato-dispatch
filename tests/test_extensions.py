import httpx
import pytest

from scripts.endurance import run
from scripts.simulate import auth
from tests.helpers import World
from tomato.db import transaction
from tomato.security import actor


def call(name, args=None):
    return {"function": {"name": name, "arguments": {} if args is None else args}}


def test_native_tools_are_order_scoped_and_grounded(api, monkeypatch):
    world = World(api)
    oid = world.ready()
    monkeypatch.setenv("SUPPORT_MODEL", "qwen3:0.6b")
    requests = []

    async def model(self, url, json):
        assert url == "http://127.0.0.1:11434/api/chat"
        assert oid not in str(json) and world.customer["token"] not in str(json)
        requests.append(json)
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "message": {
                    "content": "Order delivered yesterday",
                    "tool_calls": [call("classify_delay")],
                }
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", model)
    assert world.ask(oid, who=world.stranger).status_code == 403
    assert not requests
    result = world.ask(oid, "Why is it late?").json()
    assert result["planner"] == "ollama" and result["status"] == "READY"
    assert result["tools"] == ["get_order", "get_tracking", "classify_delay"]
    assert "yesterday" not in result["answer"] and "READY" in result["answer"]
    assert world.ask(oid, "Where is my order?").json()["planner"] == "fallback"


@pytest.mark.parametrize(
    "reply",
    [
        {},
        {"tool_calls": [call("cancel_order")]},
        {"tool_calls": [call("get_tracking", {"order_id": "other"})]},
        {"tool_calls": [call("clarify"), call("classify_delay")]},
        None,
    ],
)
def test_invalid_tool_request_or_outage_preserves_facts(api, monkeypatch, reply):
    world = World(api)
    oid = world.ready()
    monkeypatch.setenv("SUPPORT_MODEL", "local-test")

    async def bad_model(self, url, json):
        if reply is None:
            raise httpx.ConnectError("offline")
        return httpx.Response(
            200, request=httpx.Request("POST", url), json={"message": reply}
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", bad_model)
    result = world.ask(oid, "Where is my order?").json()
    assert (
        result["planner"] == "fallback"
        and result["order_id"] == oid
        and result["status"] == "READY"
    )


def test_board_restricts_fleet_data_and_excludes_stale_riders(api):
    w = World(api, 1)
    oid = w.ready()
    rider = w.riders[0]
    w.accept(rider, w.wait(rider)[0]).raise_for_status()
    with transaction() as db:
        operator = actor(db, "admin", 12, 77)
    assert api.get("/admin/board").status_code == 401
    assert api.get("/admin/board", headers=auth(w.customer)).status_code == 403
    response = api.get("/admin/board", headers=auth(operator)).raise_for_status()
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["fleet"][0]["carrying"] == 1
    assert (
        response.json()["totals"]["used"] == response.json()["totals"]["available"] == 1
    )
    assert response.json()["orders"][0]["id"] == oid
    assert w.customer["id"] not in response.text and "token" not in response.text
    with transaction() as db:
        db.execute("UPDATE fixes SET seen=seen-62")
    data = api.get("/admin/board", headers=auth(operator)).json()
    assert not data["fleet"] and data["orders"][0]["online"] is False
    assert data["totals"]["online"] == data["totals"]["used"] == 0
    base = str(api.base_url).split("/api")[0]
    assert api.get(base + "/demo/board").status_code == 404
    assert api.get(base + "/ops/").status_code == 200


def test_board_totals_cover_more_than_the_display_limits(api):
    w = World(api, 1)
    with transaction() as db:
        operator = actor(db, "admin", 12, 77)
        for _ in range(500):
            actor(db, "rider", 12, 77, 2)
    for _ in range(151):
        w.create().raise_for_status()
    data = api.get("/admin/board", headers=auth(operator)).raise_for_status().json()
    assert len(data["orders"]) == 150 and len(data["fleet"]) == 500
    with transaction(False) as db:
        last = db.execute("SELECT max(rider) FROM fixes").fetchone()[0]
    assert last not in {r["id"] for r in data["fleet"]}
    result = api.get(
        "/admin/board", params={"search": last}, headers=auth(operator)
    ).json()
    assert result["fleet_matches"] == 1 and result["fleet"][0]["id"] == last
    assert result["totals"] == data["totals"]
    focused = api.get(
        "/admin/board", params={"focus": last}, headers=auth(operator)
    ).json()
    assert len(focused["fleet"]) == 500 and focused["fleet"][0]["id"] == last
    assert data["totals"] == {
        "active": 151,
        "in_transit": 0,
        "pending": 0,
        "online": 501,
        "available": 501,
        "capacity": 1002,
        "used": 0,
    }


def test_volume_harness_isolated_and_last_wave():
    result = run(31, 25)
    assert (
        result["checks"]["delivered"] == 31 and result["checks"]["remaining_jobs"] == 0
    )
