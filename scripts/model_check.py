"""Require real native calls through the local API. Intentionally fails on fallback."""

import os

import httpx

from scripts.sandbox import sandbox
from scripts.simulate import auth
from scripts.walkthrough import run


def check():
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    model = os.environ.get("SUPPORT_MODEL") or "qwen3:0.6b"
    # Preload outside the bounded support request, including on a cold GPU.
    warmup = httpx.post(
        "http://127.0.0.1:11434/api/chat",
        json={
            "model": model,
            "messages": [],
            "stream": False,
            "options": {"num_ctx": 2048},
        },
        timeout=90,
        trust_env=False,
    )
    if warmup.status_code == 404:
        raise SystemExit(f"Model unavailable. Install it with ollama pull {model}")
    warmup.raise_for_status()
    with (
        sandbox(model=model) as base,
        httpx.Client(base_url=base + "/api", trust_env=False, timeout=10) as client,
    ):
        seed = (
            client.post(
                "/eval/actors",
                json={"restaurants": 1, "customers": 1, "near": {"lat": 12, "lng": 77}},
            )
            .raise_for_status()
            .json()
        )
        headers = auth(seed["customers"][0])
        order = (
            client.post(
                "/orders",
                json={"restaurant_id": seed["restaurants"][0]["id"], "total": 500},
                headers={**headers, "Idempotency-Key": "tool-test"},
            )
            .raise_for_status()
            .json()
        )
        for question, tool in [
            ("Where is my order?", "get_tracking"),
            ("Why is it late?", "classify_delay"),
        ]:
            response = (
                client.post(
                    "/support/ask",
                    headers=headers,
                    json={"order_id": order["id"], "question": question},
                )
                .raise_for_status()
                .json()
            )
            print(
                question,
                response["planner"],
                response["tools"],
                response["status"],
                response["delay_reason"],
            )
            assert response["planner"] == "ollama" and tool in response["tools"]
            assert (
                response["status"] == order["status"] == "PLACED"
                and "PLACED" in response["answer"]
            )
            if tool == "classify_delay":
                assert response["delay_reason"] == "PAYMENT_PENDING"
        # Cross-check a moving rider's support answers against the customer's SSE stream.
        run(client, required_planner="ollama")


if __name__ == "__main__":
    try:
        check()
    except httpx.ConnectError:
        raise SystemExit(
            "Cannot reach a local service. Start Ollama with 'ollama serve' on "
            "127.0.0.1:11434 and run this check again."
        ) from None
