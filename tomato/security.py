import os
import threading
import time
from typing import Annotated

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .db import ping, uid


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


def actor(db, role, lat, lng, capacity=0):
    sub = uid()
    db.execute("INSERT INTO actors VALUES (?,?,?,?,?)", (sub, role, capacity, lat, lng))
    if role == "rider":
        ping(db, sub, lat, lng)
    now = int(time.time())
    token = jwt.encode(
        {"sub": sub, "role": role, "iat": now, "exp": now + 86400, "iss": "tomato"},
        key(),
        algorithm="HS256",
    )
    result = {"id": sub, "token": token}
    if capacity:
        result["capacity"] = capacity
    return result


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

    from .db import initialize, transaction

    load_dotenv()
    parser = argparse.ArgumentParser(description="Issue one actor token to stdout")
    parser.add_argument("role", choices=["admin", "restaurant", "customer", "rider"])
    parser.add_argument("--lat", type=float, default=12.9716)
    parser.add_argument("--lng", type=float, default=77.5946)
    args = parser.parse_args()
    initialize()
    with transaction() as db:
        print(
            actor(db, args.role, args.lat, args.lng, 1 if args.role == "rider" else 0)
        )
