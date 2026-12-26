# Tomato Dispatch

[Live dispatch demo](https://tomato.trishank.me/) · [Swagger UI](https://tomato.trishank.me/docs) · [Health check](https://tomato.trishank.me/health)

A single-city delivery backend with a durable dispatch queue, spatial rider search, signed payments, live SSE tracking and order support. FastAPI serves HTTP and SSE. A background consumer runs independently of request handlers. SQLite with WAL and R-tree keeps reservations, state transitions and queue operations in one transactional store.

[Five-minute walkthrough](docs/walkthrough.md) · [Architecture and data model](ARCHITECTURE.md) · [Design decisions](docs/decisions.md) · [50,000-order results](docs/endurance.json)

## Test logins

Open the base URL in a private browser window for the **live demo**. Select **New order** to simulate a delivery or use **Benchmarks → Run a claim race** to watch two concurrent accepts. Select **Track order** for the customer's live status, ETA and support tools. The map is an original, schematic illustration of Bengaluru with accelerated travel. ETAs use ordinary riding speed.

Use **API docs** or open **/docs** directly for the evaluator API. On a server with `ENABLE_EVAL=true`, expand **POST /api/eval/actors**, select **Try it out** and execute the example. This issues fresh 24-hour JWTs for disposable accounts. No shared password is needed. The demo runs against a separate temporary database. Its orders and riders never enter the evaluation queue.

| Role | How to sign in | What to try |
|---|---|---|
| Customer | Paste `customers[0].token` into Swagger's **Authorize** dialog. | Create an order with a new `Idempotency-Key`, the returned restaurant ID and `total: 25000`. Read the order, track it or ask about delays. |
| Restaurant | Switch to `restaurants[0].token`. | After a signed payment succeeds, mark the order ACCEPTED and then READY. |
| Rider | Use the token and ID from the same entry in `riders`. | Send location updates, poll offers, accept within 30 seconds and report pickup and delivery. |
| Admin | On the API host, run `uv run python -m tomato.security admin` against the same database. | Use the issued token at `/ops/` or in Swagger for protected metrics. Public provisioning excludes admins. |

Use **Logout** in Swagger before changing roles. The [API guide](#api-guide) covers signed payment requests and streaming. For a complete scripted delivery, use the local walkthrough below. The [environment template](.env.example) lists the settings. Keep generated JWTs and private keys out of Git.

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

## AI usage log

| Date | AI assistance | Verification |
|---|---|---|
| 22–24 Dec 2026 | OpenAI Codex helped design the transactional queue, wrote backend modules and tests, reviewed concurrency failures, and implemented the dashboard, benchmarks and documentation. | Local HTTP rehearsals, competing worker processes, load simulations and Docker restart tests. |
| 26 Dec 2026 | Codex reproduced scheduling starvation and inaccurate recovery explanations, implemented fixes, added browser and streaming checks, and prepared the submission documentation. | Two-area backlog, missed-wakeup race, recovery history, route comparison, 500 SSE streams and a 50,000-order service-layer audit. |
| 26 Dec 2026 | Codex configured Compute Engine, TLS and a hosted contract test. | Private Brave window, live order lifecycle, model tool calls and a 300-order run against the HTTPS endpoint. |
| 26 Dec 2026 | Codex implemented the public map, illustrated interface, isolated demo process and proxy timeout fix. | Order creation, competing accepts, customer tracking and support in desktop and mobile layouts. |

At runtime, optional Qwen3 through Ollama selects among `get_tracking`, `classify_delay` and `clarify`. The backend binds the authenticated order through `get_order`, validates tool choices and renders facts from stored data. [Support code](tomato/support.py) and [model adapter](tomato/assistant.py) show the boundary.

## Try one delivery

With Python 3.11+ and [uv](https://docs.astral.sh/uv/) installed, run from this directory.

```sh
uv sync --locked
uv run python -m scripts.walkthrough
```

The walkthrough starts an isolated server on a free loopback port. It creates one order twice, blocks unpaid acceptance, signs a payment, checks replay rejection, races two rider claims, then moves the rider while printing the customer's live stream and support answers. It exits after delivery.

For a persistent local API, run the following commands.

```sh
uv run python -m scripts.configure
uv run uvicorn tomato.main:app --host 127.0.0.1 --port 8000
```

Open [Swagger UI](http://127.0.0.1:8000/docs), [OpenAPI JSON](http://127.0.0.1:8000/openapi.json) or [health](http://127.0.0.1:8000/health). Configuration creates an ignored `.env` with a random JWT key, evaluation actors enabled and the required test webhook secret. Existing configuration is preserved.

## Follow live deliveries

Run `uv run python -m scripts.demo` and open [the demo city](http://127.0.0.1:8010/ops/?demo=1). This standalone process creates orders, pays, dispatches and moves 20 simulated riders through the HTTP API. It uses a temporary database and pauses the simulation after 90 seconds without a viewer. Select an order to see its stops or search the fleet and inspect a rider's slots. The map is schematic and travel is accelerated.

For the persistent API, open [the operator console](http://127.0.0.1:8000/ops/) and enter the `token` value from `uv run python -m tomato.security admin`. The page keeps the token in memory. Its protected `GET /api/admin/board` snapshot reports citywide totals and shows details for up to 500 online riders, the oldest 150 active orders and 60 recent events. Fleet search matches names and rider IDs across all online riders before the 500-row limit. Select a delivery to see the same numbered stops as the rider, the selected stops highlighted, and additional seconds relative to a direct trip from the current fix. Only the disposable demo exposes an unauthenticated board.

## Reproduce the evaluation

```sh
uv run python -m pytest -q
uv run python -m scripts.rehearse
uv run python -m scripts.simulate
uv run python -m scripts.simulate --orders 300
uv run python -m scripts.simulate --orders 300 --duration 100
uv run python -m scripts.simulate --orders 60 --riders 10 --capacity 1 --hold 3
uv run python -m scripts.simulate --orders 300 --ignore-riders 10 --mixed-capacity --timeout 150
uv run python -m scripts.simulate --orders 60 --riders 20 --mixed-capacity --speed-kmh 450 --duration 45 --timeout 160
uv run python -m scripts.fanout
uv run --with playwright==1.66.1 python -m playwright install chromium --only-shell
uv run --with playwright==1.66.1 python -m scripts.browser_check
uv run python -m scripts.endurance --output data/endurance.json
uv run python -m scripts.container_check
```

The rehearsal starts an empty loopback API and executes an [independent client](scripts/contract.py) in another process. It checks the documented paths, role boundaries, idempotency, signed payments, nearest-rider selection, eight simultaneous claims, SSE, ETA and support. To use a separately started **empty evaluation instance**, run `uv run python -m scripts.contract http://127.0.0.1:8000`. The client creates data and signs events with the evaluation secret.

Set `REAL_TIMERS=1` before pytest to include a 61-second wall-clock test for expiry, reassignment, silence and return to service. The normal suite also forces these deadlines directly. Tests use HTTP sockets, four competing worker processes, duplicate webhook deliveries, parallel idempotent creates and simultaneous accepts. The CI workflow checks formatting, lint, real timers, integration tests, a 300-order burst and container recovery. The container check requires Docker. It builds the image, uses a random loopback port, kills the test container with an order at READY, recreates it on the same private volume, verifies the order and accepts its offer. The script removes its disposable container and volume on exit.

The simulator defaults to 200 orders and 100 moving riders. GPS heartbeats run independently of polling and simulated travel. Use `--hold` for seconds spent in transit and `--capacity` for rider slots. It starts a separate server process and an empty temporary database. Use `--url https://your-host` to exercise a **dedicated empty evaluation deployment** with the same `WEBHOOK_SECRET`. Other online riders could receive its offers. It posts signed payments, advances the restaurant workflow, polls offers, sends two concurrent claims per offer, simulates pickup and delivery, and reads back every order as its customer. Failed invariants or the 120-second timeout exit with an error.

### How to interpret a run

The mixed workload seeds half the fleet with one slot and the rest with the configured capacity. Ignoring riders continue to ping and let their reservations expire. The speed option follows the actual pickup and delivery sequence, interpolating positions between five-second GPS reports and reporting arrivals. Use 22 km/h and a longer timeout for unaccelerated travel. The example uses accelerated travel. The fan-out check holds five authenticated connections for each of 100 orders, then verifies all 500 receive their own updated rider location and ETA. The browser check runs against a fresh local API at desktop and phone widths.

The simulator reports p95 READY-to-offer and READY-to-claim times from server timestamps. Elapsed time includes seeding and customer verification. Duplicate claim counts represent competing requests by the same rider. The regression suite also covers simultaneous expirations across riders, process death during a claim, backlogs, failed jobs and stale assignments. Use a fresh sandbox for comparable results. The one-second default travel time exercises slot reuse. Real-world throughput depends on available riders and route duration.

### Local verification

The [accelerated volume run](docs/endurance.json) delivered 50,000 orders in 824.525 seconds with 50,000 matching payments and closed offers, zero invalid assignment histories and no outstanding jobs or reservations. SQLite integrity and foreign key checks passed. The p95 READY-to-offer time was 367.71 ms. This run overlapped other local tests and the second half ran more slowly. It calls services in waves of 25 against a real database, excluding HTTP, per-request JWT decoding, signature parsing, travel time and streaming.

The isolated [Windows loopback HTTP run](docs/http-simulation.json) with 300 orders arriving over 100 seconds and 100 moving riders completed in 104.935 seconds. All 300 competing claims returned a conflict. Peak load was two, with 2,100 location posts. P95 was 97 ms to offer and 1.731 seconds to claim. Maximum observed time to offer was 228 ms. A run overlapping the volume test finished in 116.209 seconds with a 16.248-second p95 time to claim. Resource contention matters when interpreting these measurements.

Additional local checks included a 300-order burst in 30.291 seconds with a 1.551-second p95 to offer, a 300-order mixed fleet run with 16 ignored offers and 300 deliveries in 61.014 seconds, and 60 deliveries with 20 riders following accelerated route stops in 69.525 seconds. The 500-stream check measured 171 ms p95 from server GPS receipt to client event. These results depend on available hardware and other workloads.

The [two-area regression](tests/test_backlog.py) places 99 riders on existing deliveries, queues 200 incompatible trips, then adds one compatible order next to a free rider. All 300 orders got one attempt each and the maximum time to a first attempt was 433 ms. This is a service-layer scheduling test. It intentionally leaves incompatible orders waiting.

## API guide

Use `Authorization: Bearer <token>` on protected calls. Swagger's **Authorize** accepts the token alone. JWTs expire after 24 hours. The evaluation endpoint cannot create admins. An operator with server access can run `uv run python -m tomato.security admin` to issue a token against the configured database. The same CLI supports customer, restaurant and rider roles.

`POST /api/auth/renew` with a valid bearer token issues a replacement for the same identity and invalidates its older tokens. For an expired token, an operator can run `uv run python -m tomato.security --renew ACTOR_ID` after verifying identity. `--revoke ACTOR_ID` disables the account. Operator renewal also restores disabled accounts. CLI output contains private credentials. Existing streams recheck authorization on wakeup.

Production restaurants publish their own menu with `PUT /api/restaurants/{id}/menu` and a complete price list such as `{"prices":{"Dosa":12500,"Tea":3000}}`. Authenticated clients fetch it with GET at the same path. Submit item names and quantities. Optional client prices and totals must match the published list. A menu change leaves the purchased item prices and total intact on idempotent retries.

### 1. Seed an evaluation city

`POST /api/eval/actors` accepts the following JSON when `ENABLE_EVAL=true`.

```json
{"riders":2,"restaurants":1,"customers":1,"near":{"lat":12.97,"lng":77.59},"rider_capacity":2}
```

The response contains `riders`, `restaurants` and `customers` arrays with `id` and `token` on each actor plus `capacity` on riders. All start at `near`. Each rider has an initial server-timestamped fix. Update it with `POST /api/riders/{id}/location` and a body such as `{"lat":12.969,"lng":77.59}` every five seconds. Coordinates are decimal degrees. Timestamps are Unix seconds.

### 2. Create and pay

As the customer, use `POST /api/orders` with `Idempotency-Key: lunch-42` and the restaurant's ID.

```json
{
  "restaurant_id": "<restaurant-id>",
  "items": [{"name":"Dosa","quantity":2,"price":12500}],
  "dropoff": {"lat":12.99,"lng":77.59}
}
```

Amounts are positive integer minor units. Drop-off defaults to the customer's seeded position. The evaluator can submit `total` alone or quoted item prices only when evaluation is enabled, both actors were created by the evaluation endpoint and the restaurant has no menu. Supplying both requires an exact match. A published menu always takes precedence.

The order includes `id`, `status`, `total`, `paid` and `rider_id`. Initial creation returns 201. The same customer, key and normalized body return the current order with 200. A different body on the same key returns 409. A unique database constraint enforces the customer/key pair across concurrent requests.

Send the following event to `POST /api/payments/webhook` as JSON without a bearer token.

```json
{"id":"evt-42","type":"payment.succeeded","data":{"order_id":"<order-id>","amount":25000}}
```

The `X-Signature` header is `t=<unix seconds>,v1=<hex>`. Compute HMAC-SHA256 with `WEBHOOK_SECRET` over the ASCII timestamp, a period and the exact transmitted body bytes. See `signed()` in [the simulator](scripts/simulate.py). The server compares signatures in constant time and enforces a five-minute clock window. Invalid signatures return 401. Duplicate event IDs, second payments, amount mismatches and closed orders return 409. Recording the event and marking the order paid share one transaction.

### 3. Prepare, claim and deliver

Send `{"status":"ACCEPTED"}` or the next target state to `POST /api/orders/{id}/status`. Payment allows the restaurant to accept. Rider acceptance is a separate action.

| Current | Action | Actor | Result |
|---|---|---|---|
| PLACED, paid | ACCEPTED | Owning restaurant | Preparation starts |
| ACCEPTED | READY | Owning restaurant | Queue job committed with the order |
| READY | Accept offer | Offered rider | Rider assigned, status stays READY |
| READY, assigned | PICKED_UP | Assigned rider | Route updated |
| PICKED_UP | DELIVERED | Assigned rider | Capacity released, tracking ends |
| PLACED | CANCELLED | Customer, restaurant or admin | Order closed |
| ACCEPTED or READY | CANCELLED | Restaurant or admin | Job and reservation closed |

Cancellation after pickup and skipping or reversing a step are rejected. Payment history survives cancellation. Refunds are outside this mock provider.

- `GET /api/riders/{id}/offers` returns `{"offers":[{"offer_id":"…","order_id":"…"}]}`. Add `?timing=true` for the simulator's `offered_at` and `expires_at` fields.
- `POST /api/riders/{id}/offers/{offerId}/accept` takes no body and returns the assigned order.
- `GET /api/riders/{id}/route` gives ordered stops and cumulative ETAs for active deliveries.
- `GET /api/orders/{id}` permits the owning customer, restaurant, assigned rider during active delivery or admin. After cancellation or delivery the rider loses access to the customer's destination.

Errors share one envelope, for example `{"error":{"code":"OFFER_CLOSED","message":"Offer expired or closed"}}`. Authentication failures use 401, authorization failures 403, unknown resources 404, state conflicts 409, validation failures 422 and throttling 429.

### 4. Track and ask for help

```sh
curl -N -H "Authorization: Bearer $CUSTOMER_TOKEN" "http://127.0.0.1:8000/api/orders/$ORDER_ID/track"
```

Use a streaming HTTP client with a bearer header. Customers can subscribe only to their own orders. The server sends a snapshot immediately. Committed status and location changes wake subscribers sharing one per-order snapshot. Authorization is shared only within one snapshot and principal generation. Token rotation wakes affected streams. A journal range read runs only for a potential gap in event IDs. A fallback read every three seconds covers other processes and missed notifications. Streams wake at the offline deadline, send idle comments about every 10 to 13 seconds and close on terminal status or session expiry. Concurrent limits are eight per identity, 16 per order and 1,000 per process. Each `data:` line holds one JSON object.

```json
{"order_id":"…","status":"PICKED_UP","paid":true,"rider_id":"…","location":{"lat":12.987,"lng":77.59,"seen_at":1797944925.51},"online":true,"eta_seconds":114}
```

Reconnect with `Last-Event-ID` from the SSE `id:` field to recover missed workflow changes. A transaction trigger journals payment, assignment and state changes. Historical frames carry `replay:true` and omit historical GPS estimates by setting location and ETA to null. Location changes reuse the workflow ID and coalesce to the newest fix. Delivered orders have ETA zero. A stale rider has no live location or ETA.

For support, send `POST /api/support/ask` with `{"order_id":"…","question":"Why is it late?"}` or `"Where is my order?"`. The default planner combines explicit phrases with a local multinomial naive Bayes classifier. An unsupported question prompts clarification. The response identifies the planner and lists the tools executed. Status, location, delay evidence and ETA come exclusively from a fresh database snapshot.

### Optional native model calls

If Ollama is stopped, start it in a separate terminal with `ollama serve`. Run `ollama pull qwen3:0.6b`, set `SUPPORT_MODEL=qwen3:0.6b` in `.env` and restart the API. Run `uv run python -m scripts.model_check` to preload the model and require native calls for both questions in an isolated HTTP session. This check fails if either question takes the fallback.

To use a model with Docker, run the following commands after creating the local environment. Use the same model tag in the pull command and `SUPPORT_MODEL`. The optional Compose file starts a private Ollama service with its own model volume. The base image uses loopback, so a container without a reachable model uses the deterministic fallback if a model is configured. An empty model setting on the base service selects the local classifier.

```sh
docker compose -f compose.yaml -f compose.ollama.yaml up -d ollama
docker compose -f compose.yaml -f compose.ollama.yaml exec ollama ollama pull qwen3:0.6b
docker compose -f compose.yaml -f compose.ollama.yaml up --build -d
```

The server checks ownership before asking Ollama to choose tools. It sends the question and tool definitions, binds the order itself and checks access again before execution. It rejects model-supplied arguments and ignores generated prose. The `planner` field reports `ollama` for validated calls, `local` when the model is disabled or `fallback` when it is unavailable, busy, over the four-second deadline or inconsistent with a known intent.

`GET /api/admin/delays?limit=100` groups the oldest open orders by the same signals. Thresholds are two minutes waiting for restaurant acceptance, 20 minutes preparing, 30 seconds unassigned, 15 minutes awaiting pickup and 30 minutes in transit. Payment pending and stale location have separate codes. After automatic recovery the reason is `RIDER_REASSIGNMENT` while searching and `AWAITING_REPLACEMENT` during an outstanding replacement offer. Quarantine takes precedence as `DISPATCH_FAILURE`. `NO_SIGNAL` means the stored evidence cannot explain a delay. There is no traffic or weather feed.

## Walkthrough notes

**What prevents double assignment?** READY and its job commit together. Geographic filtering and route planning run in a read snapshot. The worker then takes `BEGIN IMMEDIATE`, confirms the observed job deadline, fix and rider load still match, and reserves a slot. A partial unique index permits one PENDING or ASSIGNED offer per order. A trigger counts both states against capacity. Accepting converts that reservation, conditionally assigns the still-unclaimed READY order and deletes its job atomically. Pickup and cancellation use the same serialization boundary.

**What happens at 30 seconds?** Acceptance checks server time after acquiring write ownership. Even before the worker runs, the expired offer returns 409. The worker retires all elapsed reservations before choosing again. Untried riders rank first by distance, followed by the least recently tried riders after a ten-second cooldown. The worker orders jobs by due time, then READY time and order ID. A failed match moves to the back of already-due work. Retries wait 1, 2, 4, then 5 seconds, with a check at the 15-second radius expansion. Slot releases, new riders, returns from silence and movement of at least 100 m wake sleeping jobs within 10 km. The worker checks a per-rider availability sequence after a no-match read. If new supply arrived while it was matching, it preserves one immediate retry in place, then yields to other due jobs if conditions keep changing.

**What happens when a rider disappears?** After 60 seconds without a fix the rider becomes offline and tracking stops reporting an ETA. At 120 seconds of silence an uncollected delivery can be revoked and requeued, with at least 60 seconds since assignment. The recovery transaction checks custody again under the writer lock. Once pickup is confirmed there is no automatic reassignment. Operators see offline deliveries in `custody_alerts` and must confirm custody with the rider.

**How does search scale?** Each rider has one current fix. A trigger updates the R-tree only when coordinates change. A bounding box narrows the search, then exact Haversine distance orders fresh eligible riders. Search starts at 5 km and expands to 10 km after 15 seconds or when at least five waiting or due jobs in the local search box exceed free slots within 5 km. The matching read runs outside the write lock. At a five-second cadence 100 riders produce about 20 writes per second.

**How does batching work?** Both pending and assigned stops participate in admission. A candidate is skipped if the projected route adds over five minutes to an existing delivery or to the new order compared with a standalone trip. For up to four remaining stops, all pickup-before-drop-off sequences are compared. Larger routes follow assignment order. ETA assumes 22 km/h, a 1.25 road detour factor and 45 seconds per stop. The detour bound is a decision-time estimate. Subsequent movement can change it.

### Operations and recovery

- `GET /health` checks DB access, worker liveness and overdue jobs. `GET /api/admin/metrics` adds queue pressure, retries, reservations, stream counts and custody alerts. It reports total committed matching attempts across queued orders, oldest queued READY age and longest unattempted wait. The most recent 1,000 orders with first offers supply the p95 first-offer time and maximum first-attempt delay, both in seconds.
- Job failures back off for 1, 2, 4 and 8 seconds. The fifth failure quarantines the job. Inspect `GET /api/admin/dispatch/failures`, correct the underlying issue and use `POST /api/admin/dispatch/failures/{id}/retry`. Lock contention does not consume a job's retry budget.
- Database startup upgrades the original unversioned schema transactionally using `PRAGMA user_version`, [migration 001](tomato/001.sql) and [migration 002](tomato/002.sql). Version 1 databases apply only the second migration, preserving pending deadlines. Matching telemetry starts on upgrade. Back up the database with SQLite's backup API before upgrading. Legacy actors default to normal pricing, legacy orders can lack item snapshots and pre-upgrade events have unknown timestamps.
- New workflow events carry `occurred_at`. Archive a consistent SQLite backup before invoking `POST /api/admin/maintenance/prune` if detailed history is required. Each admin call removes up to 1,000 closed or expired offers and 1,000 superseded events for orders closed more than 30 days ago. Repeat until both counts are zero. Final events, orders, idempotency and payment records remain. Pruning is explicit.
- Per-process token buckets permit 60 authenticated requests/s per actor with a burst of 600. GPS and support limits are 3/s and 2/s with bursts of 20 and 30. Actor creation is separately limited per IP.
- Use one always-on host. WAL permits concurrent readers and one writer. For multiple hosts, use a shared transactional reservation store, a broker for committed updates and a distributed limiter. Separate SQLite files cannot coordinate assignments.

## Deployment

The evaluation API runs on one Compute Engine VM in Mumbai. [Startup script](deploy/gce-startup.sh) and [deployment notes](deploy/README.md) cover persistence, HTTPS, model startup and verification.

Run `python -m scripts.configure` followed by `docker compose up --build -d` for a local container with a named data volume on port 8000. For a public container host, build [Dockerfile](Dockerfile), use one always-on instance, mount a persistent local volume writable by UID 10001 at `/data`, route TLS to the configured `PORT` (default 8000), disable proxy buffering for SSE and use `/health` for readiness.

| Setting | Evaluation deployment |
|---|---|
| `JWT_SECRET` | Generate a private random key of at least 32 characters and persist it across restarts |
| `WEBHOOK_SECRET` | `whsec_aiopen_r2_test` |
| `ENABLE_EVAL` | `true` |
| `DATABASE_PATH` | `/data/tomato.sqlite` in the image |

The published evaluation secret and unauthenticated seeder are for isolated test data. Disable evaluation and replace the payment key before handling real orders. Keep `.env`, database files and tokens out of source control.
