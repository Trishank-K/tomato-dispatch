# Tomato Dispatch

A single-city delivery backend with a durable dispatch queue, spatial rider search, signed payments, live SSE tracking and order support. FastAPI serves HTTP and SSE. A background consumer runs independently of request handlers. SQLite with WAL and R-tree keeps reservations, state transitions and queue operations in one transactional store.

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

## Reproduce the evaluation

```sh
uv run python -m pytest -q
uv run python -m scripts.simulate
uv run python -m scripts.simulate --orders 300
uv run python -m scripts.simulate --orders 300 --duration 100
```

Set `REAL_TIMERS=1` before pytest to include a 61-second wall-clock test for expiry, reassignment, silence and return to service. The normal suite also forces these deadlines directly. Tests use HTTP sockets, four competing worker processes, duplicate webhook deliveries, parallel idempotent creates and simultaneous accepts. The CI workflow checks formatting, lint, integration tests, a 300-order burst and the image build.

The simulator defaults to 200 orders and 100 moving riders. It starts a separate server process and an empty temporary database. Use `--url https://your-host` to exercise a **dedicated empty evaluation deployment** with the same `WEBHOOK_SECRET`. Other online riders could receive its offers. It posts signed payments, advances the restaurant workflow, polls offers, sends two concurrent claims per offer, simulates pickup and delivery, and reads back every order as its customer. Failed invariants or the 120-second timeout exit with an error.

### Measured locally

| Workload | Delivered | Duplicate claims rejected | Peak load per rider | p95 ready to offer | p95 ready to claim | Total time |
|---|---:|---:|---:|---:|---:|---:|
| 300 orders in a burst | 300 | 300 | 2 | 2.664 s | 2.946 s | 6.773 s |
| 300 orders over 100 s | 300 | 300 | 2 | 0.128 s | 1.529 s | 103.309 s |

These are individual Windows loopback runs with Python 3.15, 100 riders, 10 restaurants and two slots per rider. The paced run included 2,100 location writes. Percentiles use the server's READY transition, offer and assignment timestamps. Elapsed time includes seeding and verification. Riders simulate travel in one second to exercise slot reuse. These measurements cover the local workload only.

## API guide

Use `Authorization: Bearer <token>` on protected calls. Swagger's **Authorize** accepts the token alone. JWTs expire after 24 hours. The evaluation endpoint cannot create admins. An operator with server access can run `uv run python -m tomato.security admin` to issue a token against the configured database. The same CLI supports customer, restaurant and rider roles.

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

Amounts are positive integer minor units. For a prequoted checkout, `total` alone can replace `items`. Supplying both requires an exact match. Drop-off defaults to the customer's seeded position. The mock checkout trusts quoted prices. A production menu service would own pricing.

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

- `GET /api/riders/{id}/offers` returns `{"offers":[{"offer_id":"…","order_id":"…","offered_at":123,"expires_at":153}]}`.
- `POST /api/riders/{id}/offers/{offerId}/accept` takes no body and returns the assigned order.
- `GET /api/riders/{id}/route` gives ordered stops and cumulative ETAs for active deliveries.
- `GET /api/orders/{id}` permits the owning customer, restaurant, assigned rider or admin.

Errors share one envelope, for example `{"error":{"code":"OFFER_CLOSED","message":"Offer expired or closed"}}`. Authentication failures use 401, authorization failures 403, unknown resources 404, state conflicts 409, validation failures 422 and throttling 429.

### 4. Track and ask for help

```sh
curl -N -H "Authorization: Bearer $CUSTOMER_TOKEN" "http://127.0.0.1:8000/api/orders/$ORDER_ID/track"
```

Use a streaming HTTP client with a bearer header. Customers can subscribe only to their own orders. The server sends a snapshot immediately, checks for changes every 500 ms, emits a comment every ten idle seconds and closes on terminal status or token expiry. Each `data:` line holds one JSON object.

```json
{"order_id":"…","status":"PICKED_UP","paid":true,"rider_id":"…","location":{"lat":12.987,"lng":77.59,"seen_at":1797944925.51},"online":true,"eta_seconds":114}
```

Reconnect with `Last-Event-ID` from the SSE `id:` field to recover missed workflow changes. A transaction trigger journals payment, assignment and state changes. Historical frames carry `replay:true` and omit historical GPS estimates by setting location and ETA to null. Location changes reuse the workflow ID and coalesce to the newest fix. Delivered orders have ETA zero. A stale rider has no live location or ETA.

For support, send `POST /api/support/ask` with `{"order_id":"…","question":"Why is it late?"}` or `"Where is my order?"`. A small local multinomial naive Bayes classifier selects a read-only tool plan. The tools check ownership, read tracking and optionally classify delay evidence in one database snapshot. The response lists the tools executed. Status, location and ETA come exclusively from those results. This is a two-intent English model with templated responses and no external model dependency.

`GET /api/admin/delays?limit=100` groups the oldest open orders by the same signals. Thresholds are two minutes waiting for restaurant acceptance, 20 minutes preparing, 30 seconds unassigned, 15 minutes awaiting pickup and 30 minutes in transit. Payment pending and stale location have separate codes. `NO_SIGNAL` means the stored evidence cannot explain a delay. There is no traffic or weather feed.

## Walkthrough notes

**What prevents two riders taking one order?** READY and its queue job commit together. The worker acquires SQLite write ownership with `BEGIN IMMEDIATE` before selecting the next due job. A partial unique index allows one PENDING or ASSIGNED offer per order. A database trigger counts both states against capacity when reserving a slot. Claiming converts that reservation, conditionally updates an unassigned READY order and deletes the job in one transaction. Delivery and cancellation release the slot. A crash rolls the transaction back or leaves the complete result for the next worker.

**What if a rider accepts at 30 seconds?** The handler reads the server clock after acquiring the write lock. At or beyond expiry it returns 409 even if the worker has yet to run. The queue wakes at expiry, retires the reservation and selects the nearest untried rider. Once all have been tried, the least recently tried eligible rider gets another chance. With nobody available the job retries in one second. A silent assigned rider stays assigned to prevent a second pickup.

**How do location writes scale?** A ping upserts one row per rider. A trigger updates the R-tree only if coordinates change. Dispatch prunes by bounding box, excludes fixes aged 60 seconds or more and full riders, then ranks exact Haversine distances. The normal radius is 5 km. At 20 due jobs or after 15 seconds waiting it expands to 10 km. There is no per-ping history growth. At five-second intervals 100 riders produce about 20 writes per second.

**How does batching work?** Each free slot can receive an offer. For two orders the route planner tests every feasible stop order with pickup preceding its own drop-off. It chooses the minimum estimated completion time and reports each delivery's cumulative ETA. Travel assumes 22 km/h, a 1.25 road detour factor and 45 seconds at each stop. Above four remaining stops it follows assignment order to bound work.

**Where are the limits?** A process-local token bucket allows 60 authenticated requests per second per actor with a burst of 600. GPS and support have tighter limits of 3/s and 2/s with bursts of 20 and 30. Actor creation is separately limited per source IP. The service checks its DB, worker liveness and overdue jobs at `/health`. WAL permits concurrent readers with one writer. Subscriber reads grow with active streams. For multi-host operation, move the queue and reservation transaction to a shared transactional database, use a shared rate limiter and fan out committed changes through a broker. Never scale by giving replicas separate SQLite files.

## Deployment

Run `python -m scripts.configure` followed by `docker compose up --build -d` for a local container with a named data volume on port 8000. For a public container host, build [Dockerfile](Dockerfile), use one always-on instance, mount a persistent local volume writable by UID 10001 at `/data`, route TLS to the configured `PORT` (default 8000), disable proxy buffering for SSE and use `/health` for readiness.

| Setting | Evaluation deployment |
|---|---|
| `JWT_SECRET` | Generate a private random key of at least 32 characters and persist it across restarts |
| `WEBHOOK_SECRET` | `whsec_aiopen_r2_test` |
| `ENABLE_EVAL` | `true` |
| `DATABASE_PATH` | `/data/tomato.sqlite` in the image |

The published evaluation secret and unauthenticated seeder are for isolated test data. Disable evaluation and replace the payment key before handling real orders. Keep `.env`, database files and tokens out of source control.
