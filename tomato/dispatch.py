"""Durable timer queue. A job represents a READY order until it is claimed or cancelled."""

import logging
import math
import time

from .db import OFFER_TTL, OFFLINE, connection, transaction, uid

log = logging.getLogger(__name__)
BASE_KM = 5
SURGE_KM = 10


def distance(a, b, x, y):
    dlat, dlng = math.radians(x - a), math.radians(y - b)
    h = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(a))
        * math.cos(math.radians(x))
        * math.sin(dlng / 2) ** 2
    )
    return 12742 * math.asin(min(1, math.sqrt(h)))


def nearest(db, job, now, radius):
    lat, lng = job["lat"], job["lng"]
    dy = radius / 110
    dx = dy / max(0.00001, math.cos(math.radians(min(90, abs(lat) + dy))))
    left, right = (lng - dx, lng + dx) if abs(lng) + dx < 180 else (-180, 180)
    candidates = db.execute(
        """
      SELECT f.*, (SELECT max(expires) FROM offers WHERE order_id=? AND rider=f.rider) last_try
      FROM geo g CROSS JOIN fixes f ON f.key=g.key JOIN actors a ON a.id=f.rider
      WHERE g.min_lat<=? AND g.max_lat>=? AND g.min_lng<=? AND g.max_lng>=?
        AND f.seen>? AND (SELECT count(*) FROM offers
          WHERE rider=f.rider AND state IN ('PENDING','ASSIGNED')) < a.capacity
    """,
        (job["order_id"], lat + dy, lat - dy, right, left, now - OFFLINE),
    )
    choices = []
    for row in candidates:
        km = distance(lat, lng, row["lat"], row["lng"])
        if km <= radius:
            choices.append((row["last_try"] or 0, km, row["rider"]))
    # Untried first by distance, then rotate least recently tried.
    return min(choices)[2] if choices else None


def step():
    if (
        not connection()
        .execute("SELECT 1 FROM jobs WHERE due<=? LIMIT 1", (time.time(),))
        .fetchone()
    ):
        return False
    with transaction() as db:
        now = time.time()
        job = db.execute(
            """SELECT j.*,a.lat,a.lng,o.changed FROM jobs j
            JOIN orders o ON o.id=j.order_id JOIN actors a ON a.id=o.restaurant
            WHERE due<=? ORDER BY due LIMIT 1""",
            (now,),
        ).fetchone()
        if not job:
            return False
        oid = job["order_id"]
        db.execute(
            "UPDATE offers SET state='EXPIRED' WHERE order_id=? AND state='PENDING' AND expires<=?",
            (oid, now),
        )
        backlog = db.execute(
            "SELECT count(*) FROM (SELECT 1 FROM jobs WHERE due<=? LIMIT 20)", (now,)
        ).fetchone()[0]
        radius = SURGE_KM if backlog >= 20 or now - job["changed"] >= 15 else BASE_KM
        rider = nearest(db, job, now, radius)
        due = time.time() + (OFFER_TTL if rider else 1)
        if rider:
            db.execute(
                "INSERT INTO offers VALUES(?,?,?,?,'PENDING')", (uid(), oid, rider, due)
            )
        db.execute("UPDATE jobs SET due=? WHERE order_id=?", (due, oid))
    return True


def work(stop):
    while not stop.is_set():
        try:
            if not step():
                stop.wait(0.1)
        except Exception:
            log.exception("dispatch transaction rolled back")
            stop.wait(0.5)
