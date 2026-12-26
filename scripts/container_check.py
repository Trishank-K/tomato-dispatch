"""Build and restart a disposable, loopback-only deployment. Requires Docker."""

import json
import os
import secrets
import subprocess
import time
import uuid

import httpx

from scripts.simulate import auth, signed


def check():
    name = "tomato-check-" + uuid.uuid4().hex
    env = {
        **os.environ,
        "JWT_SECRET": secrets.token_urlsafe(48),
        "ENABLE_EVAL": "true",
        "SUPPORT_MODEL": "unavailable-test-model",
        "WEBHOOK_SECRET": "whsec_aiopen_r2_test",
    }

    def docker(*args):
        return subprocess.run(
            ["docker", *args], env=env, check=True, text=True, stdout=subprocess.PIPE
        ).stdout.strip()

    def start():
        docker(
            "run",
            "--detach",
            "--name",
            name,
            "--publish",
            "127.0.0.1::8000",
            "--volume",
            name + ":/data",
            "--env",
            "JWT_SECRET",
            "--env",
            "ENABLE_EVAL",
            "--env",
            "WEBHOOK_SECRET",
            "--env",
            "SUPPORT_MODEL",
            "tomato-dispatch:local",
        )
        # Desktop may report a running container before a random host port
        # appears. Wait for its loopback binding before probing HTTP.
        for _ in range(60):
            ports = (
                json.loads(docker("inspect", name))[0]["NetworkSettings"]["Ports"] or {}
            )
            bindings = ports.get("8000/tcp") or []
            port = next(
                (b["HostPort"] for b in bindings if b["HostIp"] == "127.0.0.1"), None
            )
            if port:
                url = "http://127.0.0.1:" + port
                break
            time.sleep(0.25)
        else:
            raise RuntimeError(f"No loopback port assigned to test container: {ports}")
        for _ in range(120):
            try:
                result = httpx.get(url + "/health", timeout=1, trust_env=False)
                if result.status_code == 200:
                    return url
                error = result.text
            except httpx.TransportError as exc:
                error = str(exc)
            time.sleep(0.25)
        print(docker("logs", "--tail", "15", name))
        raise RuntimeError(f"Container did not become healthy at {url}: {error}")

    docker("build", "-t", "tomato-dispatch:local", ".")
    docker("volume", "create", name)
    try:
        with httpx.Client(base_url=start(), trust_env=False) as api:
            api.get("/docs").raise_for_status()
            seed = (
                api.post(
                    "/api/eval/actors",
                    json={
                        "riders": 1,
                        "restaurants": 1,
                        "customers": 1,
                        "near": {"lat": 12, "lng": 77},
                    },
                )
                .raise_for_status()
                .json()
            )
            customer = seed["customers"][0]
            rider = seed["riders"][0]
            shop = seed["restaurants"][0]
            order = (
                api.post(
                    "/api/orders",
                    headers={**auth(customer), "Idempotency-Key": "restart"},
                    json={"restaurant_id": seed["restaurants"][0]["id"], "total": 725},
                )
                .raise_for_status()
                .json()
            )
            fallback = (
                api.post(
                    "/api/support/ask",
                    headers=auth(customer),
                    json={"order_id": order["id"], "question": "Why is it late?"},
                )
                .raise_for_status()
                .json()
            )
            assert (
                fallback["planner"] == "fallback"
                and fallback["delay_reason"] == "PAYMENT_PENDING"
            )
            payment = json.dumps(
                {
                    "id": "evt",
                    "type": "payment.succeeded",
                    "data": {"order_id": order["id"], "amount": 725},
                }
            ).encode()
            api.post(
                "/api/payments/webhook", content=payment, headers=signed(payment)
            ).raise_for_status()
            path = "/api/orders/" + order["id"]
            for status in ("ACCEPTED", "READY"):
                order = (
                    api.post(
                        path + "/status", headers=auth(shop), json={"status": status}
                    )
                    .raise_for_status()
                    .json()
                )
        docker("rm", "--force", name)
        with httpx.Client(base_url=start(), trust_env=False) as api:
            restored = (
                api.get("/api/orders/" + order["id"], headers=auth(customer))
                .raise_for_status()
                .json()
            )
            assert restored == order
            api.post(
                "/api/riders/" + rider["id"] + "/location",
                headers=auth(rider),
                json={"lat": 12, "lng": 77},
            ).raise_for_status()
            inbox = "/api/riders/" + rider["id"] + "/offers"
            for _ in range(60):
                offers = (
                    api.get(inbox, headers=auth(rider))
                    .raise_for_status()
                    .json()["offers"]
                )
                if offers:
                    break
                time.sleep(0.25)
            assert len(offers) == 1 and offers[0]["order_id"] == order["id"]
            api.post(
                inbox + "/" + offers[0]["offer_id"] + "/accept", headers=auth(rider)
            ).raise_for_status()
            assert (
                api.post(
                    "/api/payments/webhook", content=payment, headers=signed(payment)
                ).status_code
                == 409
            )
        print(
            "Container recreation preserved the READY order, dispatch, authentication and replay protection"
        )
    finally:
        if docker("ps", "--all", "--quiet", "--filter", "name=^/" + name + "$"):
            docker("rm", "--force", name)
        docker("volume", "rm", name)


if __name__ == "__main__":
    check()
