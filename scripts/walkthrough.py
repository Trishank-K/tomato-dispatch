"""An isolated delivery, including a real SSE connection and two competing accepts."""

import json
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from scripts.sandbox import sandbox
from scripts.simulate import auth, signed


def run(api, required_planner="local"):
    point = {"lat": 12.97, "lng": 77.59}
    actors = (
        api.post(
            "/eval/actors",
            json={
                "customers": 1,
                "restaurants": 1,
                "riders": 2,
                "near": point,
                "rider_capacity": 2,
            },
        )
        .raise_for_status()
        .json()
    )
    customer, restaurant = actors["customers"][0], actors["restaurants"][0]
    far, near = actors["riders"]

    def move(rider, lat):
        api.post(
            f"/riders/{rider['id']}/location",
            headers=auth(rider),
            json={**point, "lat": lat},
        ).raise_for_status()

    move(far, 12.95)
    move(near, 12.969)
    headers = {**auth(customer), "Idempotency-Key": "demo"}
    body = {
        "restaurant_id": restaurant["id"],
        "items": [{"name": "Dosa", "price": 12500, "quantity": 2}],
        "dropoff": {**point, "lat": 12.99},
    }
    order = api.post("/orders", headers=headers, json=body).raise_for_status().json()
    oid = order["id"]
    assert api.post("/orders", headers=headers, json=body).json()["id"] == oid
    print(f"Created {oid} once for two identical requests")
    path = f"/orders/{oid}"

    def change(who, status):
        return api.post(path + "/status", headers=auth(who), json={"status": status})

    assert change(restaurant, "ACCEPTED").status_code == 409
    payment = json.dumps(
        {
            "id": "demo-payment",
            "type": "payment.succeeded",
            "data": {"order_id": oid, "amount": order["total"]},
        }
    ).encode()
    api.post(
        "/payments/webhook", headers=signed(payment), content=payment
    ).raise_for_status()
    assert (
        api.post(
            "/payments/webhook", headers=signed(payment), content=payment
        ).status_code
        == 409
    )
    print("Blocked unpaid acceptance and payment replay")
    with api.stream("GET", path + "/track", headers=auth(customer)) as stream:
        stream.raise_for_status()
        frames = (
            json.loads(line[6:])
            for line in stream.iter_lines()
            if line.startswith("data: ")
        )

        def observe(status):
            state = next(frames)
            assert state["status"] == status
            print("SSE", json.dumps(state))
            return state

        observe("PLACED")
        for status in ["ACCEPTED", "READY"]:
            change(restaurant, status).raise_for_status()
            observe(status)
        inbox = f"/riders/{near['id']}/offers"
        for _ in range(40):
            offers = (
                api.get(inbox, headers=auth(near)).raise_for_status().json()["offers"]
            )
            if offers:
                break
            time.sleep(0.1)
        assert offers and offers[0]["order_id"] == oid

        def claim():
            return api.post(
                inbox + "/" + offers[0]["offer_id"] + "/accept", headers=auth(near)
            ).status_code

        with ThreadPoolExecutor(2) as workers:
            claims = [workers.submit(claim) for _ in range(2)]
            assert sorted(f.result() for f in claims) == [200, 409]
        print("Nearest rider received the offer. One concurrent claim succeeded")
        observe("READY")
        change(near, "PICKED_UP").raise_for_status()
        observe("PICKED_UP")
        move(near, 12.987)
        latest = observe("PICKED_UP")
        for question in ("Where is my order?", "Why is it late?"):
            answer = (
                api.post(
                    "/support/ask",
                    headers=auth(customer),
                    json={"question": question, "order_id": oid},
                )
                .raise_for_status()
                .json()
            )
            print(question, answer["answer"], answer["planner"], answer["tools"])
            assert answer["planner"] == required_planner
            for field in ("order_id", "rider_id", "status", "location", "eta_seconds"):
                assert answer[field] == latest[field], field
            assert "PICKED_UP" in answer["answer"]
            if "late" in question:
                assert answer["delay_reason"] == "NO_SIGNAL"
                assert "classify_delay" in answer["tools"]
        change(near, "DELIVERED").raise_for_status()
        observe("DELIVERED")


if __name__ == "__main__":
    with sandbox() as base, httpx.Client(base_url=base + "/api", timeout=8) as api:
        run(api)
