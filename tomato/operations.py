import time

from fastapi import APIRouter

from . import live
from .db import OFFLINE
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
        db.execute("INSERT INTO jobs(order_id,due) VALUES(?,?)", (id, time.time()))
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
