"""One snapshot cache per tracked order. Writers publish keys only after COMMIT."""

import asyncio
import threading
import time
from collections import Counter
from contextlib import contextmanager

from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse

from .security import require

_lock = threading.Lock()
_channels = {}
_counts = Counter()
MAX_USER = 8
MAX_ORDER = 16
MAX_STREAMS = 1000
_inboxes = {}
MAX_WAITING_RIDERS = 1000


@contextmanager
def watch_offers(rider):
    """Register before the inbox read so a concurrent commit cannot be missed."""
    event = asyncio.Event()
    listener = (asyncio.get_running_loop(), event)
    with _lock:
        require(
            len(_inboxes) < MAX_WAITING_RIDERS or rider in _inboxes,
            429,
            "WAIT_LIMIT",
            "Too many waiting riders",
        )
        listeners = _inboxes.setdefault(rider, set())
        require(len(listeners) < 2, 429, "WAIT_LIMIT", "Close a pending offer request")
        listeners.add(listener)
    try:
        yield event
    finally:
        with _lock:
            listeners.remove(listener)
            if not listeners:
                del _inboxes[rider]


def notify_offer(rider):
    with _lock:
        listeners = tuple(_inboxes.get(rider, ()))
    for loop, event in listeners:
        try:
            loop.call_soon_threadsafe(event.set)
        except RuntimeError:
            pass  # API shutting down. The committed offer is still in SQLite.


class Channel:
    def __init__(self, oid):
        self.oid = oid
        self.rider = None
        self.loop = asyncio.get_running_loop()
        self.lock = asyncio.Lock()
        self.event = asyncio.Event()
        self.readers = 0
        self.cache = None
        self.identities = Counter()
        self.authorizations = {}
        self.refresh_at = 0

    def invalidate(self):
        self.refresh_at = 0
        self.authorizations.clear()
        self.event.set()
        self.event = asyncio.Event()

    async def permitted(self, user, verify, watch):
        # Share the lookup only for the same principal, token generation and snapshot.
        key = user["sub"], user["role"], user.get("ver", 0)
        async with self.lock:
            if watch is not self.event or key not in self.authorizations:
                valid = await run_in_threadpool(verify)
                if watch is self.event:
                    self.authorizations[key] = valid
                return valid
            return self.authorizations[key]

    async def read(self, loader):
        async with self.lock:
            watch = self.event
            if time.monotonic() >= self.refresh_at:
                self.authorizations.clear()
                self.cache = await run_in_threadpool(loader, self.oid)
                current = self.cache[1]
                with _lock:
                    self.rider = current["rider_id"]
                # A new rider might move while its assignment is being read.
                if watch is self.event:
                    delay = 3
                    if current["location"]:
                        from .db import OFFLINE

                        delay = max(
                            0.05,
                            min(
                                delay,
                                current["location"]["seen_at"] + OFFLINE - time.time(),
                            ),
                        )
                    self.refresh_at = time.monotonic() + delay
            return self.cache, watch, max(0.01, self.refresh_at - time.monotonic())


def publish(keys):
    with _lock:
        listeners = [
            c
            for c in _channels.values()
            if c.oid in keys or c.rider in keys or not keys.isdisjoint(c.identities)
        ]
    for channel in listeners:
        try:
            channel.loop.call_soon_threadsafe(channel.invalidate)
        except RuntimeError:
            # A shutting-down event loop cannot undo a committed transaction.
            pass


def subscribe(oid, sub):
    with _lock:
        channel = _channels.get(oid)
        require(
            _counts[sub] < MAX_USER
            and sum(_counts.values()) < MAX_STREAMS
            and (not channel or channel.readers < MAX_ORDER),
            429,
            "STREAM_LIMIT",
            "Close another stream before reconnecting",
        )
        if channel is None:
            channel = _channels[oid] = Channel(oid)
        _counts[sub] += 1
        channel.readers += 1
        channel.identities[sub] += 1
        return channel


def unsubscribe(channel, sub):
    with _lock:
        _counts[sub] -= 1
        if not _counts[sub]:
            del _counts[sub]
        channel.readers -= 1
        channel.identities[sub] -= 1
        if not channel.identities[sub]:
            del channel.identities[sub]
        if channel.readers == 0:
            del _channels[channel.oid]


def stats():
    with _lock:
        return {"streams": sum(_counts.values()), "tracked_orders": len(_channels)}


class Stream(StreamingResponse):
    def __init__(self, content, channel, sub):
        self.channel, self.sub = channel, sub
        super().__init__(
            content,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
            },
        )

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            unsubscribe(self.channel, self.sub)
