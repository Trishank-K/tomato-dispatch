# Tomato Dispatch

[Live dispatch](https://tomato.trishank.me/) · [API docs](https://tomato.trishank.me/docs) · [Health](https://tomato.trishank.me/health) · [Architecture](ARCHITECTURE.md) · [Deployment](deploy/README.md)

Tomato offers paid, ready orders to nearby riders and streams their progress to customers. FastAPI handles HTTP and SSE. A separate worker reads a durable SQLite queue. An R-tree narrows the rider search, and database constraints enforce one live offer per order and each rider’s capacity.

**Try it without signing in.** Select **New order** on the live site. Follow the rider on the illustrated Bengaluru map, ask about the ETA, or select **Claim race** to send two simultaneous accepts from the same rider. One succeeds and the duplicate receives HTTP 409. The shared demo uses a separate database, simulated payments and accelerated travel. ETAs assume ordinary riding speed. After 90 seconds without viewers the simulation shuts down.

## Run locally

With Python 3.11+ and [uv](https://docs.astral.sh/uv/) installed, run these commands at the repository root.

```sh
uv sync --locked
uv run python -m scripts.configure
uv run uvicorn tomato.main:app --host 127.0.0.1 --port 8000
```

Open [the demo](http://127.0.0.1:8000/) or [Swagger](http://127.0.0.1:8000/docs). Configuration creates an ignored `.env` with a random signing key and evaluation fixtures. It preserves existing settings. See [.env.example](.env.example) for every variable. For Docker, run `docker compose up --build -d` after configuration instead of starting Uvicorn. The named volume persists the database.

For a guided API trace, run `uv run python -m scripts.walkthrough`. It starts a temporary server, creates and pays for a delivery, races two claims and prints customer tracking and support responses.

## Test logins and order flow

With `ENABLE_EVAL=true`, execute `POST /api/eval/actors` in Swagger.

```json
{"riders":2,"restaurants":1,"customers":1,"near":{"lat":12.97,"lng":77.59},"rider_capacity":2}
```

Each actor gets a fresh 24-hour JWT. Paste the token alone into **Authorize** or send `Authorization: Bearer <token>`. Sign out before changing roles. All paths below start with `/api`.

1. **Customer** — Use `customers[0].token`. Send `POST /orders` with `Idempotency-Key: lunch-42` and `{"restaurant_id":"<restaurants[0].id>","total":25000}`. The default drop-off is the customer’s seeded location. An identical retry returns the same order. Changing the payload with the same key returns 409.
2. **Payment** — Send `POST /payments/webhook` with `{"id":"evt-42","type":"payment.succeeded","data":{"order_id":"<id>","amount":25000}}`. The `X-Signature` header is `t=<unix seconds>,v1=<hex HMAC-SHA256>` over the timestamp, a period and the exact body bytes. The public evaluation key is `whsec_aiopen_r2_test`. See the [independent signing example](scripts/contract.py). Invalid signatures, timestamps outside five minutes, incorrect amounts and replays are rejected.
3. **Restaurant** — Use `restaurants[0].token`. Send `POST /orders/{id}/status` with `{"status":"ACCEPTED"}`, then `READY`. The worker dispatches asynchronously.
4. **Rider** — Use the matching rider token. Send `POST /riders/{id}/location` with `{"lat":12.97,"lng":77.59}` every five seconds. A numeric device timestamp is optional. Server receipt time determines freshness. Read `GET /riders/{id}/offers`, then `POST /riders/{id}/offers/{offerId}/accept` within 30 seconds. Report `PICKED_UP` and `DELIVERED` through the order status endpoint.
5. **Customer** — Read `GET /orders/{id}` or subscribe to `GET /orders/{id}/track` with a bearer token and `Accept: text/event-stream`. Reconnect with `Last-Event-ID` for missed status changes. Send `POST /support/ask` with `{"order_id":"<id>","question":"Why is it late?"}`.
6. **Admin** — On your local API host run `uv run python -m tomato.security admin`. Enter the returned token at [Operations](http://127.0.0.1:8000/ops/) to inspect rider capacity, batched routes and activity. The public seeder cannot create admins.

Amounts are positive integer minor units. Production orders use prices published by the restaurant through `PUT /restaurants/{id}/menu`. Only evaluation customers ordering from a menu-less evaluation restaurant can submit a total alone, fully priced items, or a total with entirely unpriced item descriptions. A published menu always takes precedence. Disable evaluation and replace the public payment key before handling real orders.

## Feature status

| Scope | Status | Evidence |
|---|---|---|
| M1–M2 · Roles, validation, order states and idempotency | Implemented | [API tests](tests/test_api.py) and [identity and pricing tests](tests/test_service.py) |
| M3–M4 · GPS ingestion, offline detection, asynchronous dispatch and concurrency | Implemented | [Dispatch tests](tests/test_dispatch.py) and [backlog regression](tests/test_backlog.py) |
| M5–M6 · Live SSE, ETA, payment verification and replay prevention | Implemented | [HTTP rehearsal](scripts/contract.py) and [500-stream check](scripts/fanout.py) |
| M7 · Order support and operational delay reasons | Implemented with a local classifier and optional Ollama | [Tool tests](tests/test_extensions.py) and [recovery tests](tests/test_regressions.py) |
| G1–G2 and bonuses · Race tests, simulator, batching, surge and rate limits | Implemented | [Simulator](scripts/simulate.py), [routes](tomato/routing.py) and [dispatch policy](tomato/dispatch.py) |
| Optional operations dashboard | Implemented | [Desktop and mobile browser checks](scripts/browser_check.py) |
| Public interactive demo | Implemented | [Web client](tomato/studio) and [isolation test](tests/test_showcase.py) |

## Verification and measurements

The following tests each start an isolated server. Set `REAL_TIMERS=1` for the wall-clock offer expiry and offline test. The [CI workflow](.github/workflows/ci.yml) includes the browser, Docker recovery and mixed-capacity checks.

```sh
uv run python -m pytest -q
uv run python -m scripts.rehearse
uv run python -m scripts.simulate --orders 300 --riders 100 --duration 100
uv run python -m scripts.simulate --orders 300 --mixed-capacity --ignore-riders 10 --timeout 150
uv run python -m scripts.fanout
```

The simulator defaults to 200 orders and 100 moving riders. It signs mock payments, polls offers, races accepts and reads back each customer’s final order.

On 27 December, three runs per build in fresh two-CPU Linux containers compared the dispatch scheduling change with `c3d47fe`. Each run used `scripts.simulate --orders 300 --riders 100 --mixed-capacity` against the container. Median run p95 from READY to first offer fell from 4.436 s to 32 ms. Median run p95 to claim fell from 5.164 s to 1.359 s. Total elapsed time was similar (11.271 s versus 11.351 s). All 1,800 orders were delivered with no duplicate assignments or capacity violations.

The results below are historical measurements from 26 December 2026. Travel was accelerated. The live tests preceded the public demo rollout.

| Workload | Result | Timing |
|---|---|---|
| Live HTTPS, 100 riders, 300 orders spread over 100 seconds | 300 delivered, 300 duplicate accepts rejected | 106.743 s elapsed, 146 ms p95 to offer |
| Live HTTPS, mixed capacity, 10 riders ignoring offers | 300 delivered, 300 duplicate accepts rejected, 16 offers ignored | 57.145 s elapsed, 263 ms p95 to offer |
| Live SSE, five viewers for each of 100 orders | 500/500 correct GPS and ETA updates | 1.003 s p95 during overlapping load |
| [Local HTTP, 300 orders](docs/http-simulation.json) | 300 delivered, peak load two | 104.935 s elapsed, 97 ms p95 to offer |
| [Local service-layer endurance](docs/endurance.json) | 50,000 deliveries, matching payments, zero invalid assignment histories | 824.525 s elapsed |

The live runs overlapped in part. Neither dispatch run observed a double assignment or capacity violation. Offer latency starts at READY. Successful claim p95 rose from 2.678 s to 30.282 s when riders ignored offers. The SSE timing uses server and client clocks. The local fan-out command checks the same pattern on loopback. The endurance test uses a real database and excludes HTTP, signature parsing, travel and streaming. Reproduce it with `uv run python -m scripts.endurance --orders 50000 --output data/endurance.json`.

## AI support and usage log

The live deployment uses Qwen3 through a private Ollama sidecar. Locally, the default classifier needs no model. To enable native tool selection, run `ollama pull qwen3:0.6b`, set `SUPPORT_MODEL=qwen3:0.6b`, restart the API and run `uv run python -m scripts.model_check`. The optional [Compose override](compose.ollama.yaml) provides the sidecar.

The server checks ownership, binds `get_order` to the requested order and validates choices among `get_tracking`, `classify_delay` and `clarify`. It ignores generated prose and renders stored facts. The response reports `ollama`, `local` or `fallback` and the tools used. Operators can query `GET /api/admin/delays`.

| Date | Assistance and review |
|---|---|
| 22–24 Dec 2026 | OpenAI Codex helped design the queue and wrote backend modules, tests, dashboards and documentation. Verification included HTTP, concurrency and restart tests. |
| 26 Dec 2026 | Codex reproduced scheduling, recovery and proxy issues, implemented fixes, deployed the API and built the isolated interactive demo. Checks included live HTTPS deliveries, tracking and browser tests. |
| 26 Dec 2026 | Gemini Neon High independently reviewed the brief, code and UI, and ran edge cases. Codex checked its findings, revised validation, dispatch wakeups and tracking, and added regression tests. |
| 27 Dec 2026 | Codex profiled writer contention, revised dispatch scheduling, tested commit and rollback notifications, and benchmarked the change. |
