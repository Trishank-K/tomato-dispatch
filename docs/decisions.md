# Engineering decisions

These decisions apply to the single-city implementation. Each entry includes a condition for revisiting it.

## 01 · One transactional store for workflow and scheduling

Marking a paid order READY commits its status, journal entry and queue job in the same transaction. A worker can restart without reconciling two databases. WAL supports concurrent readers and one writer. Geographic matching and route evaluation run outside the write lock. Reservations and claims take write ownership before rechecking mutable state.

**Cost.** SQLite serializes writes. A node failure requires restoring or moving the persistent volume. If independent hosts or high sustained lock waits become necessary, migrate the transaction boundary to a shared database with spatial indexing, a unique live-offer constraint and atomic capacity reservation. Keep the queue in that database or introduce a transactional outbox.

## 02 · Reserve at offer time

An outstanding offer temporarily occupies one slot. Acceptance converts that slot. The live index protects the order and the reservation trigger enforces capacity. Delivery, expiration and cancellation release slots. Late claims check the deadline inside the transaction even when the sweeper is behind.

**Cost.** An unresponsive rider can hold capacity for 30 seconds. The worker clears elapsed reservations before retrying, rotates candidates and uses a ten-second cooldown. Monitor queue lag, pending reservations and expired offers before changing this policy.

## 03 · Spatial pruning and bounded routing

One row and bounding point per rider keep storage proportional to the fleet. The server timestamps each fix. Exact Haversine distance orders geographically eligible candidates. Route admission bounds estimated detour. Up to four pending stops permit an exhaustive pickup-before-delivery search.

**Cost.** Straight-line estimates use a speed assumption and detour factor. They cannot predict road closures or rush-hour traffic. If ETA error becomes material, compare predictions with completed trip timestamps and fit a road-time estimator. Use a different routing algorithm before raising the exact-search stop bound.

## 04 · Journal workflow changes and coalesce GPS

Customers receive current state, replayable status changes and the freshest rider fix. The streaming gateway shares snapshots by order. A fallback refresh covers stale fixes, missed local notifications and changes from other processes. Operators read bounded snapshots separately.

**Cost.** GPS history cannot be reconstructed. Workflow replay is limited by explicit retention. Larger multi-host fan-out requires brokered invalidation and shared subscriber accounting. Vehicle history would require a separate retention and privacy decision.

## 05 · Bound model authority

The support endpoint verifies ownership before inference and again before reading data. Ollama may select tracking, delay classification, both, or clarification. Arguments must be empty. The server binds the order from the authenticated request, then renders a response from fresh database facts. Two model calls can be in flight. A four-second budget bounds waiting. Unsupported model output, provider failure, overload or disagreement with a known local intent triggers the fallback.

**Cost.** Constrained English responses have less conversational range. This allows tests to verify every status, tool and ETA. Add new intents with explicit permissions, output schemas and counterexamples before expanding the tool set.

## 06 · Separate kinds of evidence

The [HTTP client](../scripts/contract.py) imports no service modules, generates its own signatures and checks the public wire contract. The [simulator](../scripts/simulate.py) tests contention with moving riders. The [volume harness](../scripts/endurance.py) runs services in serial waves over a real database to measure retained history and transaction behavior. Each uses disposable data.

**Cost.** No single run demonstrates a full day of production traffic. The volume test omits transport, JWT decoding on each request, webhook signature parsing, rider travel and subscriber fan-out. Its throughput cannot be interpreted as HTTP requests per second or a public latency guarantee.

## 07 · Fair retries and geographic wakeups

The scheduler orders work by due time. READY age and order ID break ties. Moving an unsuccessful job to a future deadline ensures other due jobs can run. Each rider has a single latest availability record with an increasing sequence. Releases and significant GPS changes publish in the same database transaction, advancing nearby sleeping deadlines. After a failed match the writer checks for newer nearby availability records and retries in place once before yielding. Matching uses a bounded cache of route geometry, with custody and position in the key. The writer still rechecks the actual reservations.

**Cost.** New capacity can cause multiple nearby jobs to be reconsidered. The five-second maximum backoff and planned surge check cover changes below the movement threshold. Track the oldest unattempted age separately from successful offer latencies to see starvation during shortages.
