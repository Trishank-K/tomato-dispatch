"""Durable queue with optimistic matching and serialized slot reservation."""

import logging
import math
import sqlite3
import time
from functools import lru_cache

from . import live
from .db import (
    OFFER_TTL,
    OFFLINE,
    SURGE_KM,
    available,
    changed,
    connection,
    dispatch_ready,
    enqueue,
    transaction,
    uid,
)
from .models import Point
from .routing import distance, optimize

log = logging.getLogger(__name__)
BASE_KM = 5
MAX_DETOUR = 300
MAX_FAILURES = 5
COOLDOWN = 10
RECOVER_AFTER = 120


def bounds(lat, lng, radius):
    dy = radius / 110
    dx = dy / max(0.00001, math.cos(math.radians(min(90, abs(lat) + dy))))
    left, right = (lng - dx, lng + dx) if abs(lng) + dx < 180 else (-180, 180)
    return lat + dy, lat - dy, right, left


def load(db, rider):
    return db.execute(
        """SELECT o.id,o.status,o.lat,o.lng,a.lat x,a.lng y FROM offers f
     JOIN orders o ON o.id=f.order_id JOIN actors a ON a.id=o.restaurant
     WHERE f.rider=? AND f.state IN ('PENDING','ASSIGNED') ORDER BY o.assigned,o.id""",
        (rider,),
    ).fetchall()


def compatible(rows, job, fix):
    if not rows:
        return True
    return fits(
        tuple((o["status"], o["x"], o["y"], o["lat"], o["lng"]) for o in rows),
        (job["lat"], job["lng"], job["dest_lat"], job["dest_lng"]),
        (fix["lat"], fix["lng"]),
    )


@lru_cache(maxsize=8192)
def fits(load, destination, position):
    """Identical geometry and custody imply the same detour, independent of IDs."""
    fix = dict(zip(("lat", "lng"), position))
    stops = []
    for i, (status, x, y, lat, lng) in enumerate(load):
        if status == "READY":
            stops.append((i, "pickup", x, y))
        stops.append((i, "dropoff", lat, lng))
    extra = [(-1, "pickup", *destination[:2]), (-1, "dropoff", *destination[2:])]

    def eta(seq):
        return {
            s["order_id"]: s["eta_seconds"]
            for s in optimize(seq, fix)
            if s["action"] == "dropoff"
        }

    baseline = eta(stops) | eta(extra)
    return all(
        seconds <= baseline[oid] + MAX_DETOUR
        for oid, seconds in eta(stops + extra).items()
    )


def nearest(db, job, now):
    lat, lng = job["lat"], job["lng"]
    Point(lat=lat, lng=lng)
    # Order in SQLite so a match usually needs just one row crossing into Python.
    # SQL math is optional on some platform builds of SQLite.
    if db.execute(
        "SELECT sqlite_compileoption_used('ENABLE_MATH_FUNCTIONS')"
    ).fetchone()[0]:
        km = """12742*asin(min(1,sqrt(
            pow(sin(radians(f.lat-:lat)/2),2) +
            cos(radians(:lat))*cos(radians(f.lat))*pow(sin(radians(f.lng-:lng)/2),2))))"""
    else:
        db.create_function("km", 4, distance, deterministic=True)
        km = "km(:lat,:lng,f.lat,f.lng)"
    top, bottom, right, left = bounds(lat, lng, SURGE_KM)
    params = {
        "lat": lat,
        "lng": lng,
        "top": top,
        "bottom": bottom,
        "right": right,
        "left": left,
        "order": job["order_id"],
        "since": now - OFFLINE,
        "cool": now - COOLDOWN,
        "radius": SURGE_KM,
        "base": BASE_KM,
    }
    candidates = db.execute(
        f"""
      WITH pool AS MATERIALIZED (
       SELECT f.*,a.capacity,{km} km,
        (SELECT max(expires) FROM offers WHERE order_id=:order AND rider=f.rider) last_try,
        (SELECT count(*) FROM offers WHERE rider=f.rider AND state IN ('PENDING','ASSIGNED')) used
       FROM geo g CROSS JOIN fixes f ON f.key=g.key JOIN actors a ON a.id=f.rider
       WHERE g.min_lat<=:top AND g.max_lat>=:bottom AND g.min_lng<=:right AND g.max_lng>=:left
        AND f.seen>:since AND a.disabled=0)
      SELECT *, (SELECT coalesce(sum(capacity-used),0) FROM pool WHERE km<=:base) supply
          FROM pool WHERE used<capacity AND km<=:radius
          AND (last_try IS NULL OR last_try<=:cool) ORDER BY last_try,km,rider
    """,
        params,
    )
    expanded = True if now - job["changed"] >= 15 else None
    for fix in candidates:
        rider = fix["rider"]
        if fix["km"] > BASE_KM and expanded is None:
            top, bottom, right, left = bounds(lat, lng, BASE_KM)
            demand = db.execute(
                """SELECT count(*) FROM jobs j JOIN orders o ON j.order_id=o.id
             JOIN actors a ON a.id=o.restaurant WHERE (j.waiting=1 OR j.due<=?) AND j.failures=0
             AND a.lat BETWEEN ? AND ? AND a.lng BETWEEN ? AND ?""",
                (now, bottom, top, left, right),
            ).fetchone()[0]
            expanded = demand >= 5 and demand > fix["supply"]
        if fix["km"] > BASE_KM and not expanded:
            continue
        rows = load(db, rider) if fix["used"] else []
        if compatible(rows, job, fix):
            radius = SURGE_KM if fix["km"] > BASE_KM else BASE_KM
            return rider, fix["seen"], rows, radius
    return None


def expire(now):
    # Free all elapsed slots before any retry chooses a rider.
    if (
        connection()
        .execute(
            "SELECT 1 FROM offers WHERE state='PENDING' AND expires<=? LIMIT 1", (now,)
        )
        .fetchone()
    ):
        with transaction() as db:
            expired = db.execute(
                "UPDATE offers SET state='EXPIRED' WHERE state='PENDING' AND expires<=? RETURNING rider",
                (now,),
            ).fetchall()
            for rider in {row[0] for row in expired}:
                available(db, rider, now)


def recover():
    """Only revoke pre-pickup custody, serialized with pickup and fresh GPS."""
    sql = """SELECT o.id,o.rider FROM orders o JOIN fixes f ON f.rider=o.rider
        WHERE o.status='READY' AND o.assigned<=? AND f.seen<=? LIMIT 100"""
    now = time.time()
    cutoff = (now - OFFLINE, now - RECOVER_AFTER)
    if connection().execute(sql, cutoff).fetchone():
        with transaction() as db:
            for o in db.execute(sql, cutoff).fetchall():
                db.execute(
                    "UPDATE offers SET state='CLOSED' WHERE order_id=? AND state='ASSIGNED'",
                    (o["id"],),
                )
                db.execute(
                    "UPDATE orders SET rider=NULL,assigned=NULL,recovered_at=? WHERE id=?",
                    (now, o["id"]),
                )
                enqueue(db, o["id"], now)
                changed(o["id"], o["rider"])


def failed(job, error):
    with transaction() as db:
        key = job["order_id"], job["due"]
        count = job["failures"] + 1
        reason = type(error).__name__
        if count >= MAX_FAILURES:
            if db.execute("DELETE FROM jobs WHERE order_id=? AND due=?", key).rowcount:
                db.execute(
                    "INSERT INTO dead_letters VALUES(?,?,?,?)",
                    (job["order_id"], count, reason, time.time()),
                )
        else:
            db.execute(
                """UPDATE jobs SET failures=?,last_error=?,waiting=0,due=?
             WHERE order_id=? AND due=?""",
                (count, reason, time.time() + 2 ** (count - 1), *key),
            )


def step():
    now = time.time()
    if (
        not connection()
        .execute("SELECT 1 FROM jobs WHERE due<=? LIMIT 1", (now,))
        .fetchone()
    ):
        return False
    expire(now)
    job = None
    try:
        # Do geographic filtering and route permutations without holding the writer.
        with transaction(False) as db:
            job = db.execute(
                """SELECT j.*,a.lat,a.lng,o.changed,o.lat dest_lat,o.lng dest_lng
                FROM jobs j JOIN orders o ON o.id=j.order_id JOIN actors a ON a.id=o.restaurant
                WHERE j.due<=? ORDER BY j.due,o.changed,j.order_id LIMIT 1""",
                (now,),
            ).fetchone()
            if not job:
                return False
            generation = db.execute(
                "SELECT coalesce(max(seq),0) FROM availability"
            ).fetchone()[0]
            started = time.time()
            choice = nearest(db, job, now)
        oid = job["order_id"]
        with transaction(reservation=True) as db:
            now = time.time()
            if not db.execute(
                "SELECT 1 FROM jobs WHERE order_id=? AND due=?", (oid, job["due"])
            ).fetchone():
                return True
            if choice:
                rider, seen, rows, radius = choice
                if (
                    not db.execute(
                        """SELECT 1 FROM fixes f JOIN actors a ON a.id=f.rider
                    WHERE f.rider=? AND f.seen=? AND f.seen>? AND a.disabled=0 AND a.capacity>?""",
                        (rider, seen, now - OFFLINE, len(rows)),
                    ).fetchone()
                    or load(db, rider) != rows
                ):
                    return True
                due = now + OFFER_TTL
                offer_id = uid()
                db.execute(
                    "INSERT INTO offers VALUES(?,?,?,?,'PENDING')",
                    (offer_id, oid, rider, due),
                )
                db.execute(
                    "INSERT INTO offer_terms(offer_id,radius_km) VALUES(?,?)",
                    (offer_id, radius),
                )
            else:
                arrivals = db.execute(
                    "SELECT lat,lng FROM availability WHERE seq>?", (generation,)
                )
                if any(
                    distance(job["lat"], job["lng"], *fix) <= SURGE_KM
                    for fix in arrivals
                ):
                    # Preserve one retry in place, then yield to other due work even
                    # if GPS keeps changing throughout every matching snapshot.
                    db.execute(
                        """UPDATE jobs SET due=CASE WHEN rechecking THEN ? ELSE due END,
                        rechecking=1,waiting=0 WHERE order_id=?""",
                        (now, oid),
                    )
                    return True
                delay = min(5, 2 ** min(3, job["misses"]))
                due = now + delay
                if now < job["changed"] + 15:
                    due = min(due, job["changed"] + 15)
            db.execute(
                """UPDATE orders SET match_attempts=match_attempts+1,
                first_attempt=coalesce(first_attempt,?),first_offer=coalesce(first_offer,?)
                WHERE id=?""",
                (started, now if choice else None, oid),
            )
            db.execute(
                "UPDATE jobs SET due=?,waiting=?,rechecking=0,misses=?,failures=0,last_error=NULL WHERE order_id=?",
                (due, int(choice is None), 0 if choice else job["misses"] + 1, oid),
            )
    except Exception as exc:
        if job is None or (
            isinstance(exc, sqlite3.OperationalError)
            and getattr(exc, "sqlite_errorcode", None)
            in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
        ):
            raise
        log.exception("Dispatch failed for %s", job["order_id"])
        failed(job, exc)
        return True
    if choice:
        # Never expose a reservation until its transaction has committed.
        live.notify_offer(rider)
    return True


def work(stop):
    next_check = 0
    while not stop.is_set():
        try:
            if time.monotonic() >= next_check:
                recover()
                next_check = time.monotonic() + 1
            # Clear before checking the queue so a commit during step cannot
            # be lost. The timeout covers deadlines and other processes.
            dispatch_ready.clear()
            if not step():
                dispatch_ready.wait(0.05)
        except Exception:
            log.exception("Dispatch store unavailable")
            stop.wait(0.5)
