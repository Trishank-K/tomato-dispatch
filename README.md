# Tomato Dispatch

[Live dispatch](https://tomato.trishank.me/) · [API docs](https://tomato.trishank.me/docs) · [Health](https://tomato.trishank.me/health) · [Architecture](ARCHITECTURE.md) · [Benchmarks](BENCHMARKS.md) · [Deployment](deploy/README.md)

Tomato offers paid, ready orders to nearby riders and streams their progress to customers. FastAPI handles HTTP and SSE. A separate worker reads a durable SQLite queue. An R-tree narrows the rider search, and database constraints enforce one live offer per order and each rider’s capacity.

**300 orders, 100 moving riders, 105.15 seconds.** In the [public HTTPS benchmark on `8f879d6`](BENCHMARKS.md#production-dispatch), the simulator verified every delivery from the customer’s account. It raced two requests for each offer and observed one successful claim every time. The 95th percentile from READY to first offer was **15.9 ms**.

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
2. **Payment** — Send `POST /payments/webhook` with `{"id":"evt-<id>","type":"payment.succeeded","data":{"order_id":"<id>","amount":25000}}`. Replace both `<id>` placeholders with the new order ID so each payment has a unique event ID. The `X-Signature` header is `t=<unix seconds>,v1=<hex HMAC-SHA256>` over the timestamp, a period and the exact body bytes. The public evaluation key is `whsec_aiopen_r2_test`. See the [independent signing example](scripts/contract.py). Invalid signatures, timestamps outside five minutes, incorrect amounts and replays are rejected.
3. **Restaurant** — Use `restaurants[0].token`. Send `POST /orders/{id}/status` with `{"status":"ACCEPTED"}`, then `READY`. The worker dispatches asynchronously.
4. **Rider** — Use the matching rider token. Send `POST /riders/{id}/location` with `{"lat":12.97,"lng":77.59}` every five seconds. A numeric device timestamp is optional. Server receipt time determines freshness. Read `GET /riders/{id}/offers`, then `POST /riders/{id}/offers/{offerId}/accept` within 30 seconds. Report `PICKED_UP` and `DELIVERED` through the order status endpoint.
5. **Customer** — Read `GET /orders/{id}` or subscribe to `GET /orders/{id}/track` with a bearer token and `Accept: text/event-stream`. Reconnect with `Last-Event-ID` for missed status changes. Send `POST /support/ask` with `{"order_id":"<id>","question":"Why is it late?"}`.
6. **Admin** — On your local API host run `uv run python -m tomato.security admin`. Enter the returned token at [Operations](http://127.0.0.1:8000/ops/) to inspect rider capacity, batched routes and activity. The public seeder cannot create admins.

Amounts are positive integer minor units. Production orders use prices published by the restaurant through `PUT /restaurants/{id}/menu`. Only evaluation customers ordering from a menu-less evaluation restaurant can submit a total alone, fully priced items, or a total with entirely unpriced item descriptions. A published menu always takes precedence. Disable evaluation and replace the public payment key before handling real orders.

### Rider and operator controls

All paths below use the same `/api` prefix and bearer tokens.

* `GET /riders/{id}/offers` still returns immediately. An idle rider can use `GET /riders/{id}/offers?wait=10` to wait up to ten seconds for an offer. The response shape is unchanged. Reconnect on an empty list, and keep sending GPS every five seconds. Set the client timeout above the wait. The 30-second acceptance window starts when dispatch reserves the offer.
* Send an optional `seq` with GPS updates, for example `{"lat":12.97,"lng":77.59,"seq":42}`. Persist the counter across restarts. Once enabled for a rider, missing or non-increasing sequences return `409 STALE_LOCATION` without refreshing the 60-second heartbeat. The server reports the last accepted sequence in the error message.
* A rider can call `POST /riders/{id}/offers/{offerId}/reject` before expiry to release the slot immediately. Acceptance rechecks the original pickup radius, current route and GPS freshness. An invalidated offer returns 409 and wakes the worker. Poll again for a new offer ID.
* Live ETAs use recent GPS speed when available. [Routing and filtering](ARCHITECTURE.md#matching-and-recovery) describe the fallback, limits and detour policy.
* Paid cancellations and valid late payment receipts enter a durable refund queue. Admins read `GET /admin/refunds` and record an external confirmation with `POST /admin/refunds/{order_id}/resolve` and `{"reference":"provider-42"}`. The mock provider has no money-transfer API. A late receipt still returns 409 and leaves the order cancelled.
* Scrape `GET /admin/metrics/prometheus` with an admin bearer token for Prometheus text gauges. The existing `GET /admin/metrics` returns JSON and custody details. The scrape omits personal identifiers and latency gauges with no samples.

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

Run these checks locally. The HTTP scripts start temporary servers with fresh databases. Set `REAL_TIMERS=1` for the wall-clock offer expiry and offline test. The [CI workflow](.github/workflows/ci.yml) also checks browser behavior and Docker recovery.

```sh
uv run python -m pytest -q
uv run python -m scripts.rehearse
uv run python -m scripts.simulate --orders 300 --riders 100 --duration 100
uv run python -m scripts.simulate --orders 300 --riders 100 --duration 100 --long-poll
uv run python -m scripts.simulate --orders 300 --mixed-capacity --ignore-riders 10 --timeout 150
uv run python -m scripts.fanout
```

The simulator defaults to 200 orders and 100 moving riders. It signs mock payments, polls offers, races accepts and reads back each customer’s final order.

The optional `--long-poll` mode uses a separate HTTP connection pool for idle riders. Budget up to one additional connection per rider so waiting requests cannot block GPS or claims. The simulator reports offer requests started, empty responses and READY-to-claim p95 in both modes.

### Production results · 27 December 2026

Across 13 stages on `8f879d6`, the public API returned **479,190 HTTP responses**. The simulator verified **7,950 deliveries** with no observed double assignments, capacity violations or HTTP 5xx responses. These were synthetic orders with signed mock payments and accelerated travel.

| Workload | Result |
|---|---|
| 900 orders, 300 riders | All three runs delivered within 120 s. Final customer checks finished at 120.45 s, 121.24 s and 112.43 s. |
| 3,000 orders over 15 minutes, 200 riders | All delivered. READY to first offer took 24.3 ms at p95. |
| 1,000 concurrent SSE connections for five minutes | 60,000 of 60,000 GPS updates received with ETA changes. Send-to-event latency was 98.5 ms at p95. |
| 50 offers left to expire | All late claims returned 409. All replacements went to different riders within 55 ms of expiry. |

See [benchmark methods and limits](BENCHMARKS.md) for claim latency, the effect of client connection limits, the separate local 50,000-order test and [commands to verify the evidence](BENCHMARKS.md#verify-the-results).

## AI support and usage log

The live deployment uses Qwen3 through a private Ollama sidecar. Locally, the default classifier needs no model. To enable native tool selection, run `ollama pull qwen3:0.6b`, set `SUPPORT_MODEL=qwen3:0.6b`, restart the API and run `uv run python -m scripts.model_check`. The optional [Compose override](compose.ollama.yaml) provides the sidecar.

The server checks ownership, binds `get_order` to the requested order and validates choices among `get_tracking`, `classify_delay` and `clarify`. It ignores generated prose and renders stored facts. The response reports `ollama`, `local` or `fallback` and the tools used. Operators can query `GET /api/admin/delays`.

| Date | Assistance and review |
|---|---|
| 22–24 Dec 2026 | OpenAI Codex helped design the queue and wrote backend modules, tests, dashboards and documentation. Verification included HTTP, concurrency and restart tests. |
| 26 Dec 2026 | Codex reproduced scheduling, recovery and proxy issues, implemented fixes, deployed the API and built the isolated interactive demo. Checks included live HTTPS deliveries, tracking and browser tests. |
| 26 Dec 2026 | Gemini Neon High independently reviewed the brief, code and UI, and ran edge cases. Codex checked its findings, revised validation, dispatch wakeups and tracking, and added regression tests. |
| 27 Dec 2026 | Codex profiled writer contention, revised dispatch scheduling, tested commit and rollback notifications, and benchmarked the change. |
| 27 Dec 2026 | Codex ran the extended local and production tests, checked delivery and conflict counts, and prepared the benchmark report and sanitized measurements. |
| 27 Dec 2026 | Codex implemented claim revalidation, offer rejection, GPS ordering, adaptive ETAs, refund reconciliation and Prometheus gauges. [Motion and payment tests](tests/test_motion_and_refunds.py) and [dispatch races](tests/test_dispatch.py) cover the changes. |
| 27 Dec 2026 | Codex added optional long polling for rider offers, [tested wakeups and token checks](tests/test_offer_wait.py), and compared the two polling modes with the HTTP simulator. |
