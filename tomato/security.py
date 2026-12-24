import os
import threading
import time
from contextlib import contextmanager
from typing import Annotated

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .db import changed, ping, transaction, uid
from .models import Point


class Problem(Exception):
    def __init__(self, status, code, message):
        self.status, self.code, self.message = status, code, message


def require(condition, status, code, message):
    if not condition:
        raise Problem(status, code, message)


def enabled():
    return os.getenv("ENABLE_EVAL", "").lower() in ("1", "true", "yes")


def key():
    secret = os.getenv("JWT_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError("Set JWT_SECRET to at least 32 random characters")
    return secret


def webhook_key():
    secret = os.getenv("WEBHOOK_SECRET")
    if not secret:
        raise RuntimeError("Set WEBHOOK_SECRET")
    return secret.encode()


def actor(db, role, lat, lng, capacity=0, *, evaluation=False):
    Point(lat=lat, lng=lng)
    sub = uid()
    db.execute(
        "INSERT INTO actors(id,role,capacity,lat,lng,evaluation) VALUES (?,?,?,?,?,?)",
        (sub, role, capacity, lat, lng, evaluation),
    )
    if role == "rider":
        ping(db, sub, lat, lng)
    return issue(sub, role, capacity, 0)


def issue(sub, role, capacity, generation):
    now = int(time.time())
    token = jwt.encode(
        {
            "sub": sub,
            "role": role,
            "iat": now,
            "exp": now + 86400,
            "iss": "tomato",
            "ver": generation,
        },
        key(),
        algorithm="HS256",
    )
    result = {"id": sub, "token": token}
    if capacity:
        result["capacity"] = capacity
    return result


def valid(db, user):
    return (
        db.execute(
            "SELECT 1 FROM actors WHERE id=? AND role=? AND generation=? AND disabled=0",
            (user["sub"], user["role"], user.get("ver", 0)),
        ).fetchone()
        is not None
    )


def rotate(db, sub, *, revoke=False):
    row = db.execute(
        """UPDATE actors SET generation=generation+1,disabled=? WHERE id=?
        RETURNING role,capacity,generation""",
        (revoke, sub),
    ).fetchone()
    require(row, 404, "NOT_FOUND", "Unknown actor")
    changed(sub)
    if revoke:
        return {"revoked": sub}
    return issue(sub, *row)


class Limiter:
    """Process-local token buckets. Entries expire after idle periods."""

    def __init__(self):
        self.lock = threading.Lock()
        self.buckets = {}
        self.sweep = 0

    def check(self, scope, identity, burst, rate):
        now = time.monotonic()
        with self.lock:
            if now > self.sweep:
                self.buckets = {
                    k: v for k, v in self.buckets.items() if v[1] > now - 600
                }
                self.sweep = now + 60
            k = scope, identity
            tokens, then = self.buckets.get(k, (burst, now))
            tokens = min(burst, tokens + (now - then) * rate)
            require(tokens >= 1, 429, "RATE_LIMIT", "Too many requests. Retry later.")
            self.buckets[k] = tokens - 1, now


limits = Limiter()
bearer = HTTPBearer(auto_error=False)


async def authenticate(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
):
    require(credentials, 401, "UNAUTHORIZED", "A bearer token is required")
    try:
        claims = jwt.decode(
            credentials.credentials,
            key(),
            algorithms=["HS256"],
            issuer="tomato",
            options={"require": ["exp", "sub", "role", "iat"]},
        )
    except jwt.InvalidTokenError:
        raise Problem(401, "UNAUTHORIZED", "Invalid or expired token")
    limits.check("api", claims["sub"], 600, 60)
    return claims


@contextmanager
def authenticated(user, write=False):
    """Recheck account status inside the same transaction as the protected action."""
    with transaction(write) as db:
        require(
            valid(db, user) and user["exp"] > time.time(),
            401,
            "UNAUTHORIZED",
            "Token is no longer active",
        )
        yield db


User = Annotated[dict, Depends(authenticate)]


def authorize(user, role, sub=None):
    require(
        user["role"] == role and (sub is None or user["sub"] == sub),
        403,
        "FORBIDDEN",
        "Actor cannot perform this action",
    )


if __name__ == "__main__":
    import argparse

    from dotenv import load_dotenv

    from .db import initialize

    load_dotenv()
    parser = argparse.ArgumentParser(description="Issue one actor token to stdout")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "role", nargs="?", choices=["admin", "restaurant", "customer", "rider"]
    )
    mode.add_argument(
        "--renew",
        metavar="ACTOR_ID",
        help="Reissue for an existing actor, restoring access",
    )
    mode.add_argument(
        "--revoke",
        metavar="ACTOR_ID",
        help="Disable an actor and invalidate prior tokens",
    )
    parser.add_argument("--lat", type=float, default=12.9716)
    parser.add_argument("--lng", type=float, default=77.5946)
    args = parser.parse_args()
    initialize()
    with transaction() as db:
        if args.role:
            result = actor(
                db, args.role, args.lat, args.lng, 1 if args.role == "rider" else 0
            )
        else:
            result = rotate(db, args.renew or args.revoke, revoke=bool(args.revoke))
    print(result)
