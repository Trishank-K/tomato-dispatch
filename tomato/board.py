"""Read-only, bounded projection for dispatch operations."""

import time

from fastapi import APIRouter, Response

from .db import OFFLINE
from .security import User, authenticated, authorize
from .tracking import snapshot

router = APIRouter(tags=["Operations"])


def project(db, labels=None):
    now = time.time()
    labels = labels or {}

    def name(key):
        return labels.get(key, key[:6].upper())

    # Count the whole city in the same snapshot, even when map detail is capped.
    totals = dict(
        db.execute(
            """SELECT count(*) active, count(*) FILTER (WHERE status='PICKED_UP') in_transit
        FROM orders WHERE status NOT IN ('CANCELLED','DELIVERED')"""
        ).fetchone()
    )
    totals["pending"] = db.execute(
        "SELECT count(*) FROM offers WHERE state='PENDING' AND expires>?", (now,)
    ).fetchone()[0]
    totals.update(online=0, available=0, capacity=0, used=0)
    fleet = []
    for row in db.execute(
        """WITH online AS (
            SELECT f.rider id, f.lat, f.lng, f.seen, a.capacity,
            (SELECT count(*) FROM offers WHERE rider=f.rider AND state='ASSIGNED') carrying,
            (SELECT count(*) FROM offers WHERE rider=f.rider AND state='PENDING' AND expires>?) reserved
            FROM fixes f JOIN actors a ON a.id=f.rider
            WHERE f.seen>? AND a.disabled=0
        )
        SELECT *, count(*) OVER () online, sum(capacity) OVER () slots,
            sum(carrying+reserved) OVER () used,
            sum(carrying+reserved<capacity) OVER () available
        FROM online ORDER BY id LIMIT 500""",
        (now, now - OFFLINE),
    ):
        if not fleet:
            totals.update(
                online=row["online"],
                available=row["available"],
                capacity=row["slots"],
                used=row["used"],
            )
        rider = {
            k: row[k]
            for k in ("id", "lat", "lng", "seen", "capacity", "carrying", "reserved")
        }
        rider["name"] = name(rider["id"])
        fleet.append(rider)
    orders = []
    for row in db.execute(
        """SELECT o.*,a.lat pickup_lat,a.lng pickup_lng,f.rider offered,f.expires
        FROM orders o JOIN actors a ON a.id=o.restaurant
        LEFT JOIN offers f ON f.order_id=o.id AND f.state='PENDING' AND f.expires>?
        WHERE o.status NOT IN ('CANCELLED','DELIVERED') ORDER BY o.created LIMIT 150""",
        (now,),
    ):
        current = snapshot(db, row, now)
        orders.append(
            {
                "id": row["id"],
                "status": row["status"],
                "shop": name(row["restaurant"]),
                "pickup": [row["pickup_lat"], row["pickup_lng"]],
                "drop": [row["lat"], row["lng"]],
                "created": row["created"],
                "rider": row["rider"],
                "offered": row["offered"],
                "expires": row["expires"],
                "eta": current["eta_seconds"],
                "online": current["online"],
            }
        )
    events = [
        dict(row)
        for row in db.execute("""SELECT seq,order_id,status,rider,paid,occurred_at
        FROM events ORDER BY seq DESC LIMIT 60""")
    ]
    delivered = db.execute(
        "SELECT count(*) FROM events WHERE status='DELIVERED' AND occurred_at>?",
        (now - 3600,),
    ).fetchone()[0]
    return {
        "at": now,
        "totals": totals,
        "fleet": fleet,
        "orders": orders,
        "events": events,
        "delivered": delivered,
        "queue": db.execute("SELECT count(*) FROM jobs").fetchone()[0],
        "quarantined": db.execute("SELECT count(*) FROM dead_letters").fetchone()[0],
    }


@router.get("/admin/board")
def board(user: User, response: Response):
    """Live fleet, active work and recent events. Restricted to operators."""
    authorize(user, "admin")
    response.headers["Cache-Control"] = "no-store"
    with authenticated(user) as db:
        return project(db)
