# Inside Tomato Dispatch

[Run the system](README.md) · [Deployment](deploy/README.md) · [Benchmarks](BENCHMARKS.md) · [50,000-order local report](docs/benchmarks/endurance.json)

## Runtime

One process serves evaluator API traffic and owns a background consumer. The queue and reservations are durable. The notification cache is disposable.

The public homepage runs a shared simulation. The first visitor to `/lab/state` starts a loopback-only process with the same API and worker, new signing keys, a temporary SQLite file and synthetic actors. The web client receives a bounded projection, never the actor tokens. The demo driver sends signed mock payments, races two HTTP accepts per offer and reports the returned status codes. It forwards customer SSE and support queries for known demo orders only. The demo process exits after 90 seconds without viewers or after 12 hours of continuous use. The two services share CPU and the optional model, so load can affect latency even though reservations are separate.

```mermaid
flowchart LR
  Visitor[Public demo] -->|/lab| Driver[Simulation driver]
  Driver -->|Loopback HTTP| Sandbox[Disposable API and worker]
  Sandbox --> Temp[(Temporary database)]
  C[Customer] -->|JWT + idempotency key| O[Orders]
  R[Restaurant] -->|Menu and status| O
  P[Mock payment provider] -->|Signed raw bytes| W[Webhook]
  D[Rider] -->|GPS every 5 seconds| G[Location ingestion]
  D -->|Poll and claim| A[Offer API]
  subgraph host[Single host]
    O --> DB[(SQLite WAL)]
    W --> DB
    G --> GEO[(Latest fixes + R-tree)]
    GEO --> Q[Dispatch worker]
    DB -->|Due jobs| Q
    Q -->|Reserve + set deadline| DB
    A --> DB
    DB -->|Committed changes| H[Channel per tracked order]
    GEO --> H
    DB --> S[Scoped support tools]
    M[Optional local Ollama] -->|Allowlisted calls only| S
    DB --> B[Operator projection]
  end
  H -->|SSE| C
  C -->|Question| S
  S -->|Grounded answer| C
  B -->|Admin JWT| UI[Operations dashboard]
```

The R-tree, latest fixes and order data live in the same database. The arrows separate responsibilities. All exposed services can run on loopback. The optional model sees the question text and tool definitions. The server supplies no credentials, order ID or GPS details to it. A user can still include personal information in the text they type.

## Data model

The [base schema](tomato/schema.sql) and migrations [001](tomato/001.sql) and [002](tomato/002.sql) define the following relationships.

```mermaid
erDiagram
    ACTORS ||--o{ ORDERS : places
    ACTORS ||--o{ ORDERS : prepares
    ACTORS ||--o{ MENU : publishes
    ACTORS ||--o| FIXES : reports
    FIXES ||--|| GEO : indexes
    ACTORS ||--o| AVAILABILITY : signals
    ACTORS ||--o{ OFFERS : receives
    ORDERS ||--o| PAYMENTS : settles
    ORDERS ||--o{ OFFERS : attempts
    ORDERS ||--o| JOBS : queues
    ORDERS ||--o| DEAD_LETTERS : quarantines
    ORDERS ||--|{ EVENTS : records
```

| Records | What must stay true |
|---|---|
| `actors`, `menu`, `orders` | The customer and restaurant are separate actor references. Each customer has one order per idempotency key. A stored request detects conflicting retries. Item prices are frozen at purchase. |
| `payments`, `refund_requests` | Both event and order IDs are unique. A receipt commits with either the paid timestamp or a refund request if cancellation won the race. A subsequent cancellation of a paid order queues its refund in the cancellation transaction. |
| `fixes`, `geo`, `availability`, `rider_motion` | Each rider has one current fix, an optional monotonic sequence and a speed estimate. Triggers keep R-tree coordinates in sync. The separate availability sequence tells workers when nearby supply changes. |
| `jobs`, `dead_letters` | An unassigned READY order has a scheduled job until it is claimed or quarantined. The job deadline doubles as the pending offer's expiry. Cancellation removes any outstanding work. |
| `offers`, `orders.rider` | A partial unique index permits at most one PENDING or ASSIGNED offer per order. A trigger counts both states against rider capacity. An assignment requires a matching reservation. |
| `events` | Each workflow change gets a sequence number for SSE replay. A recovery clears the current rider while preserving the assignment history. GPS fixes remain latest-only. |

## Trade-offs

| Decision | Benefit | Limit and next step |
|---|---|---|
| SQLite WAL on one persistent host | One transaction covers the order, queue, reservation and journal. | Writes serialize. For multi-host operation, move these invariants to a shared transactional store and use a broker for notifications. |
| Reserve capacity when offering | Two simultaneous claims cannot take the same slot. | An unanswered offer holds the slot for up to 30 seconds. Expiry wakes nearby waiters. |
| R-tree search and bounded routing | A spatial filter cuts the candidate set. Two-order batches can be optimized exactly. | ETA uses straight-line distance, a road factor and stop time. Calibrate against observed trips before promising arrival windows. |
| Shared SSE snapshots and a workflow journal | Subscribers can recover missed status changes without storing every GPS ping. | Historical positions are unavailable. Cross-process changes can take up to the next three-second refresh to appear. |
| Constrained AI tool selection | The server checks ownership, retrieves order facts and formats the answer. | Questions outside tracking and delay support may need clarification. Model outages fall back to local intent detection. |

### Matching and recovery

A READY transition, journal entry and dispatch job commit together. The worker orders jobs by due time, then READY age and order ID. It searches fresh rider fixes within 5 km, expanding to 10 km after 15 seconds or when local demand exceeds supply with at least five waiting or due jobs. Haversine distance ranks candidates after spatial filtering. Route admission limits added travel to five minutes at a reference speed of 22 km/h. Up to four stops use an exhaustive pickup-before-drop-off search.

Each reservation stores the radius needed for that match in `offer_terms`. Offers within 5 km keep the base radius. A match farther away uses the 10 km limit. Older offers without terms use 5 km. Under the writer lock a claim rechecks ownership, deadline, freshness, distance and detours against the other pending and assigned orders. A rider rejection or failed eligibility check closes the offer, frees capacity and requeues the order atomically. The original deadline plus a 10-second cooldown prevents immediate reoffers to the same rider.

Live ETA starts at 22 km/h and combines 70% of the prior estimate with 30% of the latest speed, bounded to 6–45 km/h before smoothing. The estimate ignores intervals under two seconds, movement below eight metres and jumps above 80 km/h. A gap of 60 seconds resets the estimate. The server times the fixes. The route, support answer, dashboard and SSE use the same 1.25 road factor and 45 seconds per stop.

The [additional tables](tomato/extensions.sql) are created if absent, without rewriting existing v2 data. Refund tracking begins with new cancellations and receipts. Operators can reconcile the oldest 100 unresolved requests at a time. A provider reference is unique and repeating the same confirmation is idempotent.

After a commit adds or advances work, an event wakes the local worker. It also checks the durable queue every 50 ms for deadlines and changes from other processes. HTTP writers queue behind one local lock so only one of them competes with the worker for the write lock at a time. This reduces reservation delays during GPS and checkout bursts. SQLite still serializes all writes with `BEGIN IMMEDIATE`.

The [scheduling comparison](BENCHMARKS.md#dispatch-scheduling) measures the trade-off. Under overlapping traffic the worker made offers sooner, while some HTTP writes took longer. The claim still depends on when a rider polls and responds.

Riders can opt into long polling with `wait=1` through `wait=10` on the offers endpoint. The API registers a listener before reading the inbox. After committing a reservation, the worker wakes only that rider's listeners. Each wake reads the current offers and rechecks authorization. A two-second refresh covers external workers, disconnected clients and revoked tokens. No transaction or worker thread stays open during the wait. Each API process admits up to 1,000 waiting riders and two overlapping waits per rider. Ordinary reads remain available when the wait limit is reached.

A missed match backs off for up to five seconds. A release, new fix or movement of at least 100 m from the last advertised position advances nearby sleeping jobs only when the rider has a free slot. All GPS fixes still update tracking. The writer checks the availability sequence after a miss to catch supply that changed during the search. Claims check the deadline under the write lock even when the expiry sweep is late.

Operators can inspect queue pressure and custody alerts at `GET /api/admin/metrics`. Job errors back off for 1, 2, 4 and 8 seconds before quarantine on the fifth failure. Inspect `GET /api/admin/dispatch/failures` and retry a corrected job with `POST /api/admin/dispatch/failures/{id}/retry`. Lock contention does not spend a retry. Before upgrading or pruning history, back up SQLite using its backup API. Migrations [001](tomato/001.sql) and [002](tomato/002.sql) use the database version to preserve existing orders.

## From payment to delivery

```mermaid
sequenceDiagram
  participant C as Customer
  participant H as API
  participant DB as SQLite
  participant W as Worker
  participant R as Rider
  C->>H: Create with scoped key
  H->>DB: Insert PLACED and price snapshot
  Note over H,DB: Payment event and paid timestamp commit together
  Note over H,DB: Restaurant accepts then marks READY
  H->>DB: Commit READY and due job together
  H-->>C: READY
  W->>DB: Read eligible riders, check routes
  W->>DB: Acquire writer and recheck job, GPS and load
  W->>DB: Reserve PENDING and set 30 s deadline
  R->>H: Poll inbox
  alt Eligible claim before deadline
    R->>H: Accept
    H->>DB: Recheck deadline, fresh GPS, radius and batch
    H->>DB: Convert slot, assign once, remove job
    DB-->>C: Committed state via SSE
    R->>H: PICKED_UP, GPS, DELIVERED
    H->>DB: Close reservation, wake waiters
  else Rejection or changed eligibility
    H->>DB: Close reservation and requeue immediately
  else Deadline reached
    H-->>R: Late accept returns 409
    W->>DB: Retire elapsed reservations and rotate candidates
  end
```

## Custody and recovery

```mermaid
stateDiagram-v2
  [*] --> PLACED
  PLACED --> ACCEPTED: Paid + restaurant
  ACCEPTED --> READY: Restaurant
  READY --> PICKED_UP: Assigned rider
  PICKED_UP --> DELIVERED: Assigned rider
  PLACED --> CANCELLED
  ACCEPTED --> CANCELLED
  READY --> CANCELLED
  state READY {
    [*] --> Waiting
    Waiting --> Offered: Reserve
    Offered --> Waiting: Expire
    Offered --> Assigned: Claim
    Assigned --> Waiting: Stale before pickup
    Waiting --> Quarantined: Fifth job failure
    Quarantined --> Waiting: Operator retry
  }
  DELIVERED --> [*]
  CANCELLED --> [*]
```

| Failure | Authority and response | Regression coverage |
|---|---|---|
| Two workers see one job | Only the writer that still sees the original deadline can reserve. The unique live-offer index is a second check. | Multi-process dispatch |
| Queue saturated with incompatible routes | Due-time ordering prevents repeat attempts from displacing older due work. Local availability changes invalidate stale misses. | [Two-area backlog](tests/test_backlog.py) and [release race](tests/test_regressions.py) |
| Two claims see one offer | The first commit changes the slot state. Later claims receive 409. | Eight-way HTTP race |
| Rider goes silent | Exclude at 60 s, revoke eligible uncollected assignments at 120 s, preserve confirmed custody | Stale recovery and live timers |
| Process dies during claim | Transaction rolls back. Another worker can process persisted jobs. | Forced subprocess exit |
| Bad job keeps failing | Backoff followed by quarantine and explicit operator retry | Queue isolation |
| Missed status during disconnect | Reconnect with Last-Event-ID. Workflow events replay and GPS refreshes to the latest fix. | Reconnection test |
| Model emits a bad call | Reject arguments and unknown tools. Execute the local plan or ask for clarification. | Scoped tool tests |

See [dispatch tests](tests/test_dispatch.py), [HTTP contract](scripts/contract.py) and [extension tests](tests/test_extensions.py).
