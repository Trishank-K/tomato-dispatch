"""Reconcile the saved benchmark summaries offline using the standard library."""

import csv
import json
from collections import Counter
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent


def load(name):
    return json.loads((HERE / f"{name}.json").read_text(encoding="utf-8"))


def check_http(target):
    report = load(target)
    stages, totals = report["stages"], report["totals"]
    assert report["target"] == target and len(stages) == 13
    statuses = Counter()
    requests = Counter()
    delivered = cancelled = probes = 0
    for name, stage in stages.items():
        result, counts = stage["result"], stage["request_counts"]
        responses, health = stage["responses"], stage["health"]
        assert not stage["errors"] and not health["failed"], name
        assert set(responses) <= {"200", "201", "409"}, name
        assert sum(counts.values()) == sum(responses.values()), name
        statuses.update(responses)
        requests.update(counts)
        probes += health["probes"]
        if "delivered" in result:
            n = result["orders"]
            assert (
                n == result["delivered"] == counts["GET order"] == responses["201"]
            ), name
            assert n == result["duplicate_claims_rejected"] == responses["409"], name
            assert counts["POST accept"] == 2 * n and result["peak_load"] <= 2, name
            assert result["last_delivery_s"] <= result["elapsed_s"], name
            assert (result["completed_in_120s"] == n) == (
                result["last_delivery_s"] <= 120
            ), name
            delivered += n
        else:
            assert responses["201"] == counts["GET order"], name
            cancelled += responses["201"]

    assert statuses == totals["statuses"] and statuses.total() == totals["requests"]
    assert delivered == totals["delivered"] == 7950 and probes == totals["probes"]
    assert requests["POST location"] == totals["gps"]
    assert cancelled == 242 and statuses["201"] == delivered + cancelled
    assert (
        max(s["health"]["empty_confirmed_s"] for s in stages.values())
        == totals["max_recovery_s"]
    )
    expiry = stages["expiry"]["result"]
    assert expiry["expired_rejected"] == expiry["reassigned"] == 50
    gps = stages["gps"]["result"]
    assert (
        gps["stale_skipped"]
        == gps["far_accepted"]
        == gps["restored_near_accepted"]
        == 20
    )
    races = stages["races"]["result"]
    assert races["completed"] and races["late_claim_http"] == 409
    cancelled_first = races["payment_cancel_races"] - races["paid_first"]
    assert statuses["409"] == (
        delivered
        + expiry["expired_rejected"]
        + races["duplicate_payments_rejected"]
        + cancelled_first
        + 1
    )
    s = stages["streams"]["result"]
    assert s["hold_s"] >= 300 and s["streams"] == requests["GET track"] == 1000
    assert s["min_events_per_stream"] == s["max_events_per_stream"] == 60
    assert s["events"] == s["expected"] == s["eta_changes"] == s["gps"] * 8 == 60000
    print(
        f"{target}: {statuses.total():,} responses, {delivered:,} deliveries, {probes:,} probes"
    )
    for name in ("baseline", "x3", "probe3", "pool48"):
        r = stages[name]["result"]
        print(
            f"  {name}: {r['completed_in_120s']}/{r['orders']} delivered in 120 s, "
            f"verified in {r['elapsed_s']:.3f} s, offer p95 {1000 * r['offer_s']['p95']:.1f} ms"
        )
    return report


def main():
    if not __debug__:
        raise SystemExit("Run without -O so that assertions are enabled.")
    live = check_http("production")
    assert live["stages"]["baseline"]["result"]["elapsed_s"] <= 120
    assert len(live["postflight"]) == 2
    for probe in live["postflight"]:
        assert probe["health"] == {"ok": True, "next_job_at": None}
    local = check_http("local")
    assert live["build"] == local["build"]
    assert (
        sum(db["counts"]["DELIVERED"] for db in local["sqlite_checks"].values())
        == local["totals"]["delivered"]
    )
    for db in local["sqlite_checks"].values():
        assert db["integrity"] == "ok"
        assert not any(v for k, v in db.items() if k not in {"counts", "integrity"})
    checks = load("endurance")["checks"]
    assert checks["delivered"] == checks["payments"] == checks["closed_offers"] == 50000
    assert checks["integrity"] == "ok"
    assert not any(
        v
        for k, v in checks.items()
        if k not in {"delivered", "payments", "closed_offers", "integrity"}
    )
    comparison = load("scheduling")
    for workloads in comparison["live_overlap"].values():
        assert workloads["tracking"]["result"]["streams"] == 500
        for name in ("paced", "mixed"):
            r = workloads[name]["result"]
            assert r["delivered"] == r["duplicate_claims_rejected"] == 300
    runs = comparison["linux_runs"]
    for build in ("before", "after"):
        times = [r["ready_to_offer_p95_s"] for r in runs if r["build"] == build]
        assert len(times) == 3
        print(f"Linux {build}: median offer p95 {1000 * median(times):,.0f} ms")
    with (HERE / "vm.csv").open(encoding="utf-8", newline="") as f:
        samples = list(csv.DictReader(f))
    assert len({s["minute_end_utc"] for s in samples}) == len(samples) == 56
    print(
        f"Peak one-minute VM CPU: {max(float(s['cpu_percent']) for s in samples):.2f}%"
    )
    print("Evidence checks passed.")


if __name__ == "__main__":
    main()
