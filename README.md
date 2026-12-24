# Tomato Dispatch

A single-city delivery backend with a durable dispatch queue, spatial rider search, signed payments, live SSE tracking and order support. FastAPI serves HTTP and SSE. A background consumer runs independently of request handlers. SQLite with WAL and R-tree keeps reservations, state transitions and queue operations in one transactional store.

[Five-minute walkthrough](docs/walkthrough.md) · [Architecture diagrams](docs/architecture.md) · [Design decisions](docs/decisions.md) · [50,000-order results](docs/endurance.json)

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

For the persistent API, open [the operator console](http://127.0.0.1:8000/ops/) and enter the `token` value from `uv run python -m tomato.security admin`. The page keeps the token in memory. Its protected `GET /api/admin/board` snapshot reports citywide totals and shows details for up to 500 online riders, the oldest 150 active orders and 60 recent events. Only the disposable demo exposes an unauthenticated board.

## Reproduce the evaluation

```sh
uv run python -m pytest -q
uv run python -m scripts.rehearse
uv run python -m scripts.simulate
uv run python -m scripts.simulate --orders 300
uv run python -m scripts.simulate --orders 300 --duration 100
uv run python -m scripts.simulate --orders 60 --riders 10 --capacity 1 --hold 3
uv run python -m scripts.endurance --output data/endurance.json
uv run python -m scripts.container_check
```

The rehearsal starts an empty loopback API and executes an [independent client](scripts/contract.py) in another process. It checks the documented paths, role boundaries, idempotency, signed payments, nearest-rider selection, eight simultaneous claims, SSE, ETA and support. To use a separately started **empty evaluation instance**, run `uv run python -m scripts.contract http://127.0.0.1:8000`. The client creates data and signs events with the evaluation secret.

Set `REAL_TIMERS=1` before pytest to include a 61-second wall-clock test for expiry, reassignment, silence and return to service. The normal suite also forces these deadlines directly. Tests use HTTP sockets, four competing worker processes, duplicate webhook deliveries, parallel idempotent creates and simultaneous accepts. The CI workflow checks formatting, lint, real timers, integration tests, a 300-order burst and container recovery. The container check requires Docker. It builds the image, uses a random loopback port, kills the test container with an order at READY, recreates it on the same private volume, verifies the order and accepts its offer. The script removes its disposable container and volume on exit.

The simulator defaults to 200 orders and 100 moving riders. GPS heartbeats run independently of polling and simulated travel. Use `--hold` for seconds spent in transit and `--capacity` for rider slots. It starts a separate server process and an empty temporary database. Use `--url https://your-host` to exercise a **dedicated empty evaluation deployment** with the same `WEBHOOK_SECRET`. Other online riders could receive its offers. It posts signed payments, advances the restaurant workflow, polls offers, sends two concurrent claims per offer, simulates pickup and delivery, and reads back every order as its customer. Failed invariants or the 120-second timeout exit with an error.

### How to interpret a run

The simulator reports p95 READY-to-offer and READY-to-claim times from server timestamps. Elapsed time includes seeding and customer verification. Duplicate claim counts represent competing requests by the same rider. The regression suite also covers simultaneous expirations across riders, process death during a claim, backlogs, failed jobs and stale assignments. Use a fresh sandbox for comparable results. The one-second default travel time exercises slot reuse. Real-world throughput depends on available riders and route duration.

### Local verification

The [accelerated volume run](docs/endurance.json) delivered 50,000 orders in 237.248 seconds with 50,000 matching payments and closed offers, zero invalid assignment histories and no outstanding jobs or reservations. SQLite integrity and foreign key checks passed. The p95 READY-to-offer time was 94.16 ms. This run calls the service layer in waves of 25 against a real database. It excludes HTTP, per-request JWT decoding, signature parsing, travel time and streaming. Use the simulator below for concurrent HTTP results.

The [Windows loopback HTTP run](docs/http-simulation.json) with 300 orders arriving over 100 seconds and 100 moving riders completed in 103.068 seconds. All 300 competing claims returned a conflict. Peak load was two, with 2,100 location posts, a 64 ms p95 time to offer and a 1.421 s p95 time to claim.

A separate 300-order burst finished in 18.277 seconds, with 3.828 s p95 to offer and 5.588 s p95 to claim. In a capacity stress run with 60 simultaneous orders, ten single-slot riders and a three-second hold, every order completed in 22.414 seconds. Waiting for a slot pushed p95 time to offer to 16.929 seconds. Each run verified the final assignment of every delivered order. Hardware, background load and travel duration affect these figures.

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

Use a streaming HTTP client with a bearer header. Customers can subscribe only to their own orders. The server sends a snapshot immediately. Committed status and location changes wake subscribers sharing one per-order snapshot. A fallback read every three seconds covers other processes and missed notifications. Streams wake at the offline deadline, send idle comments about every 10 to 13 seconds and close on terminal status or session expiry. Concurrent limits are eight per identity, 16 per order and 1,000 per process. Each `data:` line holds one JSON object.

```json
{"order_id":"…","status":"PICKED_UP","paid":true,"rider_id":"…","location":{"lat":12.987,"lng":77.59,"seen_at":1797944925.51},"online":true,"eta_seconds":114}
```

Reconnect with `Last-Event-ID` from the SSE `id:` field to recover missed workflow changes. A transaction trigger journals payment, assignment and state changes. Historical frames carry `replay:true` and omit historical GPS estimates by setting location and ETA to null. Location changes reuse the workflow ID and coalesce to the newest fix. Delivered orders have ETA zero. A stale rider has no live location or ETA.

For support, send `POST /api/support/ask` with `{"order_id":"…","question":"Why is it late?"}` or `"Where is my order?"`. The default planner combines explicit phrases with a local multinomial naive Bayes classifier. An unsupported question prompts clarification. The response identifies the planner and lists the tools executed. Status, location, delay evidence and ETA come exclusively from a fresh database snapshot.

### Optional native model calls

If Ollama is stopped, start it in a separate terminal with `ollama serve`. Run `ollama pull qwen3:0.6b`, set `SUPPORT_MODEL=qwen3:0.6b` in `.env` and restart the API. Run `uv run python -m scripts.model_check` to preload the model and require native calls for both questions in an isolated HTTP session. This check fails if either question takes the fallback.

The server checks ownership before asking Ollama to choose tools on loopback. It sends the question and tool definitions, binds the order itself and checks access again before execution. It rejects model-supplied arguments and ignores generated prose. The `planner` field reports `ollama` for validated calls, `local` when the model is disabled or `fallback` when it is unavailable, busy, over the four-second deadline or inconsistent with a known intent.

`GET /api/admin/delays?limit=100` groups the oldest open orders by the same signals. Thresholds are two minutes waiting for restaurant acceptance, 20 minutes preparing, 30 seconds unassigned, 15 minutes awaiting pickup and 30 minutes in transit. Payment pending and stale location have separate codes. `NO_SIGNAL` means the stored evidence cannot explain a delay. There is no traffic or weather feed.

## Walkthrough notes

**What prevents double assignment?** READY and its job commit together. Geographic filtering and route planning run in a read snapshot. The worker then takes `BEGIN IMMEDIATE`, confirms the observed job deadline, fix and rider load still match, and reserves a slot. A partial unique index permits one PENDING or ASSIGNED offer per order. A trigger counts both states against capacity. Accepting converts that reservation, conditionally assigns the still-unclaimed READY order and deletes its job atomically. Pickup and cancellation use the same serialization boundary.

**What happens at 30 seconds?** Acceptance checks server time after acquiring write ownership. Even before the worker runs, the expired offer returns 409. The worker retires all elapsed reservations before choosing again. Untried riders rank first by distance, followed by the least recently tried riders after a ten-second cooldown. A release wakes waiting jobs. Due jobs are served oldest READY first. No-match jobs retry after one second.

**What happens when a rider disappears?** After 60 seconds without a fix the rider becomes offline and tracking stops reporting an ETA. At 120 seconds of silence an uncollected delivery can be revoked and requeued, with at least 60 seconds since assignment. The recovery transaction checks custody again under the writer lock. Once pickup is confirmed there is no automatic reassignment. Operators see offline deliveries in `custody_alerts` and must confirm custody with the rider.

**How does search scale?** Each rider has one current fix. A trigger updates the R-tree only when coordinates change. A bounding box narrows the search, then exact Haversine distance orders fresh eligible riders. Search starts at 5 km and expands to 10 km after 15 seconds or when at least five waiting or due jobs in the local search box exceed free slots within 5 km. The matching read runs outside the write lock. At a five-second cadence 100 riders produce about 20 writes per second.

**How does batching work?** Both pending and assigned stops participate in admission. A candidate is skipped if the projected route adds over five minutes to an existing delivery or to the new order compared with a standalone trip. For up to four remaining stops, all pickup-before-drop-off sequences are compared. Larger routes follow assignment order. ETA assumes 22 km/h, a 1.25 road detour factor and 45 seconds per stop. The detour bound is a decision-time estimate. Subsequent movement can change it.

### Operations and recovery

- `GET /health` checks DB access, worker liveness and overdue jobs. `GET /api/admin/metrics` adds queue pressure, retries, reservations, stream counts and custody alerts.
- Job failures back off for 1, 2, 4 and 8 seconds. The fifth failure quarantines the job. Inspect `GET /api/admin/dispatch/failures`, correct the underlying issue and use `POST /api/admin/dispatch/failures/{id}/retry`. Lock contention does not consume a job's retry budget.
- Database startup upgrades the original unversioned schema transactionally using `PRAGMA user_version` and [migration 001](tomato/001.sql). Back up the database with SQLite's backup API before upgrading. Legacy actors default to normal pricing, legacy orders can lack item snapshots and pre-upgrade events have unknown timestamps.
- New workflow events carry `occurred_at`. Archive a consistent SQLite backup before invoking `POST /api/admin/maintenance/prune` if detailed history is required. Each admin call removes up to 1,000 closed or expired offers and 1,000 superseded events for orders closed more than 30 days ago. Repeat until both counts are zero. Final events, orders, idempotency and payment records remain. Pruning is explicit.
- Per-process token buckets permit 60 authenticated requests/s per actor with a burst of 600. GPS and support limits are 3/s and 2/s with bursts of 20 and 30. Actor creation is separately limited per IP.
- Use one always-on host. WAL permits concurrent readers and one writer. For multiple hosts, use a shared transactional reservation store, a broker for committed updates and a distributed limiter. Separate SQLite files cannot coordinate assignments.

## Deployment

Run `python -m scripts.configure` followed by `docker compose up --build -d` for a local container with a named data volume on port 8000. For a public container host, build [Dockerfile](Dockerfile), use one always-on instance, mount a persistent local volume writable by UID 10001 at `/data`, route TLS to the configured `PORT` (default 8000), disable proxy buffering for SSE and use `/health` for readiness.

| Setting | Evaluation deployment |
|---|---|
| `JWT_SECRET` | Generate a private random key of at least 32 characters and persist it across restarts |
| `WEBHOOK_SECRET` | `whsec_aiopen_r2_test` |
| `ENABLE_EVAL` | `true` |
| `DATABASE_PATH` | `/data/tomato.sqlite` in the image |

The published evaluation secret and unauthenticated seeder are for isolated test data. Disable evaluation and replace the payment key before handling real orders. Keep `.env`, database files and tokens out of source control.
