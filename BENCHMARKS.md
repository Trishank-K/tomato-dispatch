# Tomato Dispatch benchmarks

[README](README.md) · [Architecture](ARCHITECTURE.md) · [Production measurements](docs/benchmarks/production.json) · [Local measurements](docs/benchmarks/local.json) · [Verification commands](#verify-the-results)

**27 December 2026 · build `8f879d6` · [public evaluation API](https://tomato.trishank.me/docs)**

The target was 300 orders with 100 moving riders in two minutes. The last delivery finished at **103.09 seconds**. By **105.15 seconds**, every customer had read back a delivered order with the rider who won the claim. Across nine delivery runs, the simulator observed **zero double assignments and zero capacity violations** in 7,950 deliveries.

## Local verification after claim revalidation

On 27 December 2026 the updated simulator ran on Windows with isolated HTTP servers. It records an invalidated batch only when one simultaneous request reports `ROUTE_CHANGED` and the other reports `OFFER_CLOSED`. Each order still needs one successful claim, a rejected duplicate and a matching customer readback. These are new local measurements. The production results below remain attributed to `8f879d6`.

| Local workload | Delivered | Route changes | Duplicate claims rejected | Offer p95 | Claim p95 | Verified |
|---|---:|---:|---:|---:|---:|---:|
| 300 orders over 100 s, 100 riders | 300 | 14 | 300 | 19 ms | 1.552 s | 103.709 s |
| 300-order burst, 100 riders with mixed capacities, 10 ignoring offers | 300 | 12 | 300 | 62 ms | 3.404 s | 46.009 s |

Both runs observed a peak load of two and checked each rider against their own capacity. The [verification commands](README.md#verification-and-measurements) reproduce the workloads. A separate 500-stream run measured 455 ms p95 from GPS receipt to event. A 500-order service-layer run found no invalid assignment histories, outstanding jobs, live reservations or foreign key errors.

## Local rider polling comparison

On 27 December 2026, each run below used a fresh local HTTP server on Windows and a 100-second arrival window. The same simulator ran with and without `--long-poll`. Both modes used a pool of 24 connections for ordinary traffic. Long polling gave idle riders a separate pool with one connection per rider and removed the 400 ms pause between idle reads. These measurements compare the complete client strategies. They do not isolate the server notification cost.

| Orders / riders | Mode | Offer requests started | Empty responses | Offer p95 | Claim p95 |
|---|---|---:|---:|---:|---:|
| 300 / 100 | Immediate | 21,818 | 21,531 | 21 ms | 1.481 s |
| 300 / 100 | Wait up to 10 s | 1,263 | 864 | 12 ms | 0.911 s |
| 900 / 300 | Immediate | 29,323 | 28,655 | 76 ms | 5.167 s |
| 900 / 300 | Wait up to 10 s | 3,887 | 2,689 | 78 ms | 2.042 s |

Each run verified all deliveries and rejected one duplicate claim per order. Started requests include idle waits cancelled after the last delivery. To repeat the comparison, run the 300- and 900-order commands under [Verify the results](#verify-the-results) again with `--long-poll`. Clients that omit `wait` retain the original immediate response.

## Production dispatch

Times start at actor setup. **Last delivery** ends when the client receives the final delivery confirmation. **Verified** includes waiting for rider loops to stop and reading back every order. The simulator used synthetic payments and a one-second transit hold per batch.

| Workload | Orders / riders | Offer p95 (ms) | Offer p99 (ms) | Claim p95 (s) | Last delivery (s) | Verified (s) |
|---|---:|---:|---:|---:|---:|---:|
| Evaluator baseline | 300 / 100 | 15.9 | 25.8 | 1.844 | 103.09 | 105.15 |
| 1.5× | 450 / 150 | 20.2 | 29.3 | 2.434 | 106.21 | 109.06 |
| 2× | 600 / 200 | 21.1 | 27.8 | 4.135 | 106.20 | 109.82 |
| 3× | 900 / 300 | 27.5 | 35.2 | 8.895 | 113.54 | 120.45 |
| Fewer riders | 600 / 100 | 16.6 | 22.3 | 1.947 | 103.84 | 107.85 |
| Ten-restaurant burst | 300 / 100 | 27.0 | 42.6 | 2.718 | 16.07 | 18.01 |
| 15-minute arrival window | 3,000 / 200 | 24.3 | 32.6 | 3.844 | 907.51 | 925.64 |
| 3× repeat, 24 connections | 900 / 300 | 27.3 | 39.8 | 8.408 | 115.72 | 121.24 |
| 3× repeat, 48 connections | 900 / 300 | 76.5 | 119.2 | 4.117 | 107.04 | 112.43 |

**Offer** measures READY to the timestamp of the first offer observed for the order. **Claim** measures READY to successful assignment, including the time the rider spends waiting to poll and accept. Both use server timestamps. The client measures elapsed time with a monotonic clock. Each percentile describes one run.

The [simulator](scripts/simulate.py) scheduled arrivals across 100 seconds for the paced runs, with up to 16 checkouts in progress. The burst scheduled all checkouts together and split riders evenly between one and two slots. Other runs used two slots. Riders sent GPS updates on a five-second schedule. The sustained run used 1,000 customer identities with distinct order keys and scheduled 3.33 orders/s for 900 seconds.

### Why delivery and verification diverged at 3×

All three runs delivered 900 orders inside two minutes. Both 24-connection runs crossed 120 seconds during final verification. In the instrumented repeat, the client spent 94.3% of aggregate offer-poll time waiting for a connection. With 48 connections that share fell to 81.8%. Claims arrived sooner, while first-offer p95 rose from 27.3 to 76.5 ms. Only the load generator’s connection limit changed between the instrumented runs.

The [local two-CPU runs](docs/benchmarks/local.json) showed the opposite effect on completion time. With 24 connections, all 900 deliveries finished in 105.35 seconds. With 48, only 710 finished within two minutes and the last finished at 146.06 seconds. These results depend on the client, network, host and database history. They leave the maximum sustainable production rate and 24-hour capacity open.

## Correctness and live tracking

Each delivery raced two accepts for the same offer. The client required one HTTP 200 and one 409, checked pending plus active orders against rider capacity, rejected a second winner for an order and verified the final rider as the customer. The [dispatch tests](tests/test_dispatch.py) also cover concurrent workers.

| Additional stage | What the public API returned |
|---|---|
| Tracking | 125 orders × 8 authenticated streams stayed connected for 301 seconds. Each stream received 60 position updates with ETA changes. All 60,000 expected events arrived. |
| Offer expiry | 50 late claims returned 409. All 50 replacements went to different riders. The extra delay after the 30-second deadline was 47.7 ms at p95 and 54.1 ms at maximum. |
| GPS interruption | After 62 seconds of silence, 20 nearby riders were skipped in favor of fresh backups. After fresh pings the nearby riders received the next 20 orders. |
| Order and payment races | Concurrent retries avoided 168 duplicate orders and rejected 112 duplicate payments. All eight payment versus cancellation races ended cancelled, with payment recorded only in the four cases where it committed first. |

The tracking test used the full 1,000-stream limit. New subscribers could have received a rate-limit response during that window. The client timed each GPS send to receipt of the corresponding event on the same clock. Latency was **69.5 ms median, 98.5 ms p95 and 122.4 ms p99**. A fresh subscriber connected successfully in the subsequent [contract check](scripts/contract.py).

### Accounting and recovery

The [13 production stages](docs/benchmarks/production.json) recorded **479,190 HTTP responses**, including 76,754 location writes. There were 462,881 HTTP 200s, 8,192 HTTP 201s and 8,117 expected HTTP 409s. No transport errors or HTTP 5xx responses were recorded.

- The 8,192 created orders comprise 7,950 deliveries and 242 cancelled tracking and edge-case orders.
- The 8,117 conflicts comprise 7,950 duplicate claims, 50 late claims in the expiry test, 112 duplicate payments, four payments after cancellation and one additional late claim in the race test.
- All 1,016 independent health probes succeeded. One took 2.526 seconds, above the 2.5-second warning threshold. The next recovered. After each stage, two healthy, empty queue reads took at most 1.301 seconds to confirm, including a deliberate one-second gap. The queue could have drained earlier.

[Google Cloud Monitoring](docs/benchmarks/vm.csv) recorded 56 one-minute samples for the VM. Average CPU peaked at 63.55% in the minute ending 09:46 UTC and fell to 3.07% by 09:49. The busiest minutes recorded 13.41 MiB received, 8.95 MiB sent and 387.98 MiB written to disk. These host-wide readings include other activity and omit sub-minute peaks and guest RAM.

## Dispatch scheduling

SQLite serializes writes. The [worker](tomato/dispatch.py) now wakes after a commit makes work available. A process-local lock limits competing HTTP writers while the worker reserves a rider. The transaction still rechecks the job, location and capacity. See the [matching and recovery design](ARCHITECTURE.md#matching-and-recovery).

The [separate before-and-after tests](docs/benchmarks/scheduling.json) compared `c3d47fe` with `8f879d6`. Their traffic is excluded from the 13-stage totals.

| READY to first offer, p95 | Before | After |
|---|---:|---:|
| Production, paced fleet under overlap | 2,088 ms | 39 ms |
| Production, mixed-capacity burst under overlap | 3,588 ms | 71 ms |
| Local Linux, median of three run p95s per build | 4,436 ms | 32 ms |

On the same public VM, each build ran one paced fleet and one burst of 300 orders each alongside 500 tracking streams. Ten burst riders deliberately ignored offers, keeping claim p95 near 30 seconds. GPS and order creation requests in that burst took about 15% longer at p95 after the change. The local runs used fresh two-CPU containers and no ignored offers. Median total runtime was similar at 11.271 and 11.351 seconds.

## Local endurance

The [50,000-order run](docs/benchmarks/endurance.json) finished in 195.559 seconds in a separate two-CPU Linux container. All deliveries matched payments and closed offers. SQLite integrity and foreign keys passed with zero invalid assignment histories, live reservations, queued jobs or dead letters.

The [endurance script](scripts/endurance.py) calls the service layer directly, synchronously dispatching waves of 25 orders. It skips HTTP, signature verification, travel and streaming. Its rate measures that specific database workload. The two local HTTP test databases also passed integrity checks after the 13 stages.

## Verify the results

From the repository root, run the [offline evidence check](docs/benchmarks/verify.py) with Python 3.11+. It reconciles counts across the saved summaries without starting the application or contacting the live service.

```sh
python docs/benchmarks/verify.py
```

To run the corresponding workloads locally, install [uv](https://docs.astral.sh/uv/) and use the commands below. Each HTTP command starts its own temporary loopback server. The timeout allows for slower machines and final reads. The two-minute target stays the same.

```sh
uv sync --locked
uv run --locked python -m scripts.rehearse
uv run --locked python -m scripts.simulate --orders 300 --riders 100 --duration 100
uv run --locked python -m scripts.simulate --orders 900 --riders 300 --duration 100 --timeout 210
uv run --locked python -m scripts.simulate --orders 300 --riders 100 --mixed-capacity
uv run --locked python -m scripts.fanout
uv run --locked python -m scripts.endurance --orders 50000 --output data/endurance.json
```

The standard simulator reports `elapsed_s` through final verification, uses 24 connections and accepts up to 1,000 orders. The standard fan-out check opens 500 streams for one update. The recorded stress runs used extra instrumentation for the last-delivery timestamp, connection waits, repeated customer identities, sustained tracking and health probes. The commands above reproduce the core workloads. Exact production timings and the extended harness are outside their scope.

The JSON files contain aggregate results, request counts and selected timings. Durations ending in `_s` use seconds. Independent probes and the post-test contract check are excluded from workload response counts. The summaries allow count checks, while recomputing percentiles would require the original samples. The earlier [local HTTP](docs/http-simulation.json) and [Windows endurance](docs/endurance.json) samples from 26 December are retained separately.
