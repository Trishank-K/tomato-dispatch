# Inside Tomato Dispatch

[Run the system](../README.md) · [Decision records](decisions.md) · [Demo guide](walkthrough.md) · [50,000-order report](endurance.json)

## Runtime

One process serves API traffic and owns a background consumer. The queue and reservations are durable. The notification cache is disposable.

```mermaid
flowchart LR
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
  alt Claim before deadline
    R->>H: Accept
    H->>DB: Convert slot, assign once, remove job
    DB-->>C: Committed state via SSE
    R->>H: PICKED_UP, GPS, DELIVERED
    H->>DB: Close reservation, wake waiters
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
| Queue saturated with incompatible routes | Due-time ordering prevents repeat attempts from displacing older due work. Local availability changes invalidate stale misses. | [Two-area backlog](../tests/test_backlog.py) and [release race](../tests/test_regressions.py) |
| Two claims see one offer | The first commit changes the slot state. Later claims receive 409. | Eight-way HTTP race |
| Rider goes silent | Exclude at 60 s, revoke eligible uncollected assignments at 120 s, preserve confirmed custody | Stale recovery and live timers |
| Process dies during claim | Transaction rolls back. Another worker can process persisted jobs. | Forced subprocess exit |
| Bad job keeps failing | Backoff followed by quarantine and explicit operator retry | Queue isolation |
| Missed status during disconnect | Reconnect with Last-Event-ID. Workflow events replay and GPS refreshes to the latest fix. | Reconnection test |
| Model emits a bad call | Reject arguments and unknown tools. Execute the local plan or ask for clarification. | Scoped tool tests |

See [dispatch tests](../tests/test_dispatch.py), [HTTP contract](../scripts/contract.py) and [extension tests](../tests/test_extensions.py).
