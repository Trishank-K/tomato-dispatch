import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager, nullcontext
from pathlib import Path

_local = threading.local()
_writer = threading.Lock()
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
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        _local.db, _local.path = db, path
    return _local.db


def initialize():
    db = connection()
    db.execute("PRAGMA journal_mode=WAL")
    with transaction():
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version > 1:
            raise RuntimeError("Database requires a newer server")
        if version == 0:
            # executescript commits an open transaction on some Python versions.
            for name in ("schema.sql", "001.sql"):
                sql = ""
                for line in Path(__file__).with_name(name).read_text().splitlines(True):
                    sql += line
                    if sqlite3.complete_statement(sql):
                        db.execute(sql)
                        sql = ""
                if sql.strip():
                    raise RuntimeError(f"Incomplete migration in {name}")
            db.execute("PRAGMA user_version=1")


def close_connection():
    if hasattr(_local, "db"):
        _local.db.close()
        del _local.db, _local.path


@contextmanager
def transaction(write=True):
    # Acquire write ownership BEFORE reading the conditions for a transition.
    db = connection()
    # Queue local writers without SQLite's busy-handler backoff. The database
    # transaction remains the authority across independent worker processes.
    with _writer if write else nullcontext():
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        _local.changes = set()
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
    if _local.changes:
        from .live import publish

        publish(_local.changes)


def changed(*ids):
    """Notify subscribers only after a successful commit."""
    _local.changes.update(i for i in ids if i)


def ping(db, rider, lat, lng):
    seen = time.time()
    previous = db.execute("SELECT seen FROM fixes WHERE rider=?", (rider,)).fetchone()
    if previous and previous[0] <= seen - OFFLINE:
        db.execute("UPDATE jobs SET waiting=0,due=? WHERE waiting=1", (seen,))
    changed(rider)
    db.execute(
        """INSERT INTO fixes(rider,lat,lng,seen) VALUES(?,?,?,?)
        ON CONFLICT(rider) DO UPDATE SET lat=excluded.lat,lng=excluded.lng,seen=excluded.seen""",
        (rider, lat, lng, seen),
    )
    return seen
