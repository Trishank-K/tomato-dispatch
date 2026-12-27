import time

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

from . import live
from .db import OFFLINE, enqueue
from .models import RefundResolution
from .security import User, authenticated, authorize, require, rotate

router = APIRouter(tags=["Operations"])


@router.post("/auth/renew")
def renew(user: User):
    """Rotate an unexpired token. All older tokens for this identity are revoked."""
    with authenticated(user, write=True) as db:
        return rotate(db, user["sub"])


@router.get("/admin/metrics")
def metrics(user: User):
    """Current queue pressure, available riders and deliveries requiring intervention."""
    authorize(user, "admin")
    with authenticated(user) as db:
        now = time.time()

        def value(sql, *args):
            return db.execute(sql, args).fetchone()[0]

        oldest = value("SELECT min(due) FROM jobs")
        queue_stats = dict(
            db.execute(
                """SELECT
            coalesce(sum(match_attempts),0) as match_attempts,
            coalesce(max(?-o.changed),0) as oldest_ready_seconds,
            coalesce(max(CASE WHEN first_attempt IS NULL THEN ?-o.changed END),0) as oldest_unattempted_seconds
            FROM jobs j JOIN orders o ON o.id=j.order_id""",
                (now, now),
            ).fetchone()
        )
        # Recent sample remains bounded as completed orders accumulate.
        offers = db.execute("""SELECT first_offer-ready_at,first_attempt-ready_at
             FROM orders WHERE first_offer IS NOT NULL AND ready_at IS NOT NULL
             ORDER BY first_offer DESC LIMIT 1000""").fetchall()
        queue_stats["first_offer_samples"] = len(offers)
        queue_stats["first_offer_p95_seconds"] = (
            sorted(r[0] for r in offers)[(95 * len(offers) - 1) // 100]
            if offers
            else None
        )
        queue_stats["first_attempt_max_seconds"] = max(
            (r[1] for r in offers), default=None
        )
        return {
            **queue_stats,
            **live.stats(),
            "queue": value("SELECT count(*) FROM jobs"),
            "due": value("SELECT count(*) FROM jobs WHERE due<=?", now),
            "lag_seconds": max(0, now - (oldest or now)),
            "waiting": value("SELECT count(*) FROM jobs WHERE waiting=1"),
            "retrying": value("SELECT count(*) FROM jobs WHERE failures>0"),
            "quarantined": value("SELECT count(*) FROM dead_letters"),
            "online": value(
                "SELECT count(*) FROM fixes f JOIN actors a ON a.id=f.rider WHERE f.seen>? AND a.disabled=0",
                now - OFFLINE,
            ),
            "pending": value(
                "SELECT count(*) FROM offers WHERE state='PENDING' AND expires>?", now
            ),
            "assigned": value("SELECT count(*) FROM offers WHERE state='ASSIGNED'"),
            "pending_refunds": value(
                "SELECT count(*) FROM refund_requests WHERE resolved_at IS NULL"
            ),
            "custody_alerts": [
                dict(r)
                for r in db.execute(
                    """SELECT o.id order_id,o.rider rider_id,f.seen last_seen
                FROM orders o JOIN fixes f ON o.rider=f.rider WHERE o.status='PICKED_UP' AND f.seen<=?
                ORDER BY f.seen LIMIT 100""",
                    (now - OFFLINE,),
                )
            ],
        }


GAUGES = {
    "queue": "Dispatch jobs including pending offers",
    "due": "Dispatch jobs due now",
    "lag_seconds": "Lateness of the oldest due job in seconds",
    "waiting": "Jobs waiting for rider supply",
    "retrying": "Jobs retrying after a worker error",
    "quarantined": "Jobs awaiting operator retry",
    "oldest_ready_seconds": "Age of the oldest queued READY order in seconds",
    "oldest_unattempted_seconds": "Age of the oldest unattempted order in seconds",
    "first_offer_samples": "Orders in the recent offer latency sample",
    "first_offer_p95_seconds": "95th percentile READY to first offer in seconds",
    "first_attempt_max_seconds": "Maximum READY to first attempt in the offer sample in seconds",
    "online": "Enabled riders with a fresh location",
    "pending": "Unexpired pending offers",
    "assigned": "Active assignments",
    "pending_refunds": "Refund requests awaiting reconciliation",
    "streams": "Open tracking streams on this process",
    "tracked_orders": "Orders tracked on this process",
}


@router.get("/admin/metrics/prometheus", response_class=PlainTextResponse)
def prometheus(user: User):
    """Prometheus text format. Use an admin bearer token."""
    snapshot = metrics(user)
    lines = []
    for key, help_text in GAUGES.items():
        if snapshot[key] is None:
            continue
        name = f"tomato_{key}"
        lines.extend(
            [
                f"# HELP {name} {help_text}",
                f"# TYPE {name} gauge",
                f"{name} {snapshot[key]}",
            ]
        )
    return PlainTextResponse(
        "\n".join(lines) + "\n", media_type="text/plain; version=0.0.4; charset=utf-8"
    )


@router.get("/admin/refunds")
def refunds(user: User):
    """Oldest 100 unresolved provider receipts for cancelled orders."""
    authorize(user, "admin")
    with authenticated(user) as db:
        rows = db.execute(
            """SELECT r.order_id,p.event payment_event,o.total amount,r.requested_at
            FROM refund_requests r JOIN payments p USING(order_id)
            JOIN orders o ON o.id=r.order_id WHERE r.resolved_at IS NULL
            ORDER BY r.requested_at,r.order_id LIMIT 100"""
        )
        return {"refunds": [dict(row) for row in rows]}


@router.post("/admin/refunds/{id}/resolve")
def resolve_refund(id: str, body: RefundResolution, user: User):
    """Record an external refund reference. This endpoint does not move money."""
    authorize(user, "admin")
    with authenticated(user, write=True) as db:
        row = db.execute(
            "SELECT reference FROM refund_requests WHERE order_id=?", (id,)
        ).fetchone()
        require(row, 404, "NOT_FOUND", "Refund request not found")
        if row["reference"] is None:
            require(
                not db.execute(
                    "SELECT 1 FROM refund_requests WHERE reference=?", (body.reference,)
                ).fetchone(),
                409,
                "REFERENCE_USED",
                "Reference belongs to another refund",
            )
            db.execute(
                "UPDATE refund_requests SET resolved_at=?,reference=?,resolved_by=? WHERE order_id=?",
                (time.time(), body.reference, user["sub"], id),
            )
        else:
            require(
                row["reference"] == body.reference,
                409,
                "ALREADY_RESOLVED",
                "Refund already resolved",
            )
        return {"order_id": id, "reference": body.reference}


@router.get("/admin/dispatch/failures")
def failures(user: User):
    authorize(user, "admin")
    with authenticated(user) as db:
        return {
            "jobs": [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM dead_letters ORDER BY failed_at LIMIT 100"
                )
            ]
        }


@router.post("/admin/dispatch/failures/{id}/retry")
def retry(id: str, user: User):
    """Requeue only a quarantined unassigned READY order after correcting its cause."""
    authorize(user, "admin")
    with authenticated(user, write=True) as db:
        require(
            db.execute(
                """DELETE FROM dead_letters WHERE order_id=? AND EXISTS(
            SELECT 1 FROM orders WHERE id=? AND status='READY' AND rider IS NULL)""",
                (id, id),
            ).rowcount,
            409,
            "NOT_QUARANTINED",
            "No recoverable job",
        )
        enqueue(db, id, time.time())
        return {"queued": id}


@router.post("/admin/maintenance/prune")
def prune(user: User):
    """Remove up to 1000 superseded records per table for terminal orders older than 30 days."""
    authorize(user, "admin")
    cutoff = time.time() - 30 * 86400
    with authenticated(user, write=True) as db:
        offers = db.execute(
            """DELETE FROM offers WHERE id IN (
            SELECT f.id FROM offers f JOIN orders o ON f.order_id=o.id
            WHERE o.status IN ('CANCELLED','DELIVERED') AND o.changed<?
            AND f.state IN ('EXPIRED','CLOSED') LIMIT 1000)""",
            (cutoff,),
        ).rowcount
        events = db.execute(
            """DELETE FROM events WHERE seq IN (
            SELECT e.seq FROM events e JOIN orders o ON e.order_id=o.id WHERE
            o.status IN ('CANCELLED','DELIVERED') AND o.changed<? AND e.seq<
            (SELECT max(seq) FROM events WHERE order_id=e.order_id) LIMIT 1000)""",
            (cutoff,),
        ).rowcount
        return {"offers": offers, "events": events}
