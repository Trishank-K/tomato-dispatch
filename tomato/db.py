import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager, nullcontext
from pathlib import Path

from .routing import distance, estimate_speed

_local = threading.local()
_request_writers = threading.Lock()
_writer = threading.Lock()
dispatch_ready = threading.Event()
SURGE_KM = 10
OFFLINE = 60
OFFER_TTL = 30


def uid():
    return uuid.uuid4().hex


def connection():
    path = os.getenv("DATABASE_PATH", "data/tomato.sqlite")
    if getattr(_local, "path", None) != path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(
            path, isolation_level=None, timeout=10, check_same_thread=False
        )
        db.row_factory = sqlite3.Row
        db.create_function("local_km", 4, distance, deterministic=True)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        _local.db, _local.path = db, path
    return _local.db


def initialize():
    db = connection()
    db.execute("PRAGMA journal_mode=WAL")
    with transaction():
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version > 2:
            raise RuntimeError("Database requires a newer server")
        scripts = {0: ["schema.sql", "001.sql", "002.sql"], 1: ["002.sql"]}
        # executescript commits an open transaction on some Python versions.
        for name in [*scripts.get(version, []), "extensions.sql"]:
            sql = ""
            for line in Path(__file__).with_name(name).read_text().splitlines(True):
                sql += line
                if sqlite3.complete_statement(sql):
                    db.execute(sql)
                    sql = ""
            if sql.strip():
                raise RuntimeError(f"Incomplete statement in {name}")
        if version < 2:
            db.execute("PRAGMA user_version=2")


def close_connection():
    if hasattr(_local, "db"):
        _local.db.close()
        del _local.db, _local.path


@contextmanager
def transaction(write=True, *, reservation=False):
    # Acquire write ownership BEFORE reading the conditions for a transition.
    db = connection()
    # Only one request at a time contends with dispatch for the local writer.
    # BEGIN IMMEDIATE remains the authority across independent processes.
    with (
        _request_writers if write and not reservation else nullcontext(),
        _writer if write else nullcontext(),
    ):
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        _local.changes = set()
        _local.wake = False
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
    if _local.wake:
        dispatch_ready.set()
    if _local.changes:
        from .live import publish

        publish(_local.changes)


def changed(*ids):
    """Notify subscribers only after a successful commit."""
    _local.changes.update(i for i in ids if i)


def enqueue(db, order_id, now):
    db.execute("INSERT INTO jobs(order_id,due) VALUES(?,?)", (order_id, now))
    _local.wake = True


def available(db, rider, now):
    """Publish new supply in the transaction releasing the slot or updating GPS."""
    fix = db.execute(
        """SELECT f.lat,f.lng FROM fixes f JOIN actors a ON a.id=f.rider
        WHERE f.rider=? AND f.seen>? AND a.disabled=0 AND a.capacity>(
          SELECT count(*) FROM offers WHERE rider=f.rider AND state IN ('PENDING','ASSIGNED')
        )""",
        (rider, now - OFFLINE),
    ).fetchone()
    if not fix:
        return
    db.execute(
        "INSERT OR REPLACE INTO availability(rider,lat,lng) VALUES(?,?,?)",
        (rider, *fix),
    )
    # Only sleeping jobs can be accelerated. Never postpone an already-due job.
    advanced = db.execute(
        """UPDATE jobs SET waiting=0,due=?,misses=0
       WHERE waiting=1 AND due>? AND EXISTS (
         SELECT 1 FROM orders o JOIN actors a ON a.id=o.restaurant
         WHERE o.id=jobs.order_id AND a.lat BETWEEN ? AND ?
         AND local_km(a.lat,a.lng,?,?)<=?)""",
        (now, now, fix[0] - 0.1, fix[0] + 0.1, *fix, SURGE_KM),
    )
    if advanced.rowcount:
        _local.wake = True


def ping(db, rider, lat, lng, seq=None):
    seen = time.time()
    previous = db.execute(
        """SELECT f.seen,a.lat anchor_lat,a.lng anchor_lng,f.lat,f.lng,m.seq,m.speed_kmh
        FROM fixes f LEFT JOIN rider_motion m ON m.rider=f.rider
        LEFT JOIN availability a ON a.rider=f.rider WHERE f.rider=?""",
        (rider,),
    ).fetchone()
    if (
        previous
        and previous["seq"] is not None
        and (seq is None or seq <= previous["seq"])
    ):
        return previous["seen"], previous["seq"]
    speed = None
    if previous and seen - previous["seen"] < OFFLINE:
        speed = estimate_speed(previous, lat, lng, seen)
    db.execute(
        """INSERT INTO fixes(rider,lat,lng,seen) VALUES(?,?,?,?)
        ON CONFLICT(rider) DO UPDATE SET lat=excluded.lat,lng=excluded.lng,seen=excluded.seen""",
        (rider, lat, lng, seen),
    )
    if seq is not None or (previous and speed != previous["speed_kmh"]):
        db.execute(
            """INSERT INTO rider_motion(rider,seq,speed_kmh) VALUES(?,?,?)
            ON CONFLICT(rider) DO UPDATE SET seq=excluded.seq,speed_kmh=excluded.speed_kmh""",
            (rider, seq, speed),
        )
    changed(rider)
    if (
        not previous
        or previous["seen"] <= seen - OFFLINE
        or previous["anchor_lat"] is None
        or distance(lat, lng, previous["anchor_lat"], previous["anchor_lng"]) >= 0.1
    ):
        available(db, rider, seen)
    return seen, None
