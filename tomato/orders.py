import hashlib
import hmac
import re
import time
from typing import Annotated

from fastapi import APIRouter, Header, Request, Response
from starlette.concurrency import run_in_threadpool

from .db import OFFER_TTL, OFFLINE, ping, transaction, uid
from .models import (
    Change,
    Create,
    LocationReceipt,
    Offers,
    OrderView,
    Payment,
    PaymentReceipt,
    Point,
)
from .security import User, authorize, limits, require, webhook_key

router = APIRouter()


def lookup(db, oid, user=None):
    order = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    require(order, 404, "NOT_FOUND", "Order not found")
    if user and user["role"] != "admin":
        role = user["role"]
        require(
            role in ("restaurant", "customer", "rider") and user["sub"] == order[role],
            403,
            "FORBIDDEN",
            "Order belongs to another actor",
        )
    return order


def view(o):
    return {
        "id": o["id"],
        "status": o["status"],
        "total": o["total"],
        "restaurant_id": o["restaurant"],
        "rider_id": o["rider"],
        "paid": o["paid"] is not None,
        "dropoff": {"lat": o["lat"], "lng": o["lng"]},
        "created_at": o["created"],
        "updated_at": o["changed"],
        "assigned_at": o["assigned"],
    }


@router.post(
    "/orders",
    tags=["Orders"],
    status_code=201,
    response_model=OrderView,
    responses={200: {"model": OrderView, "description": "Idempotent replay"}},
)
def create_order(
    body: Create,
    user: User,
    response: Response,
    key: Annotated[
        str,
        Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^\S+$"),
    ],
):
    """Quote in integer minor units. Identical retries return the current order."""
    authorize(user, "customer")
    payload = body.model_dump_json()
    with transaction() as db:
        existing = db.execute(
            "SELECT * FROM orders WHERE customer=? AND idem=?", (user["sub"], key)
        ).fetchone()
        if existing:
            require(
                existing["payload"] == payload,
                409,
                "KEY_REUSED",
                "Key already used with a different request",
            )
            response.status_code = 200
            return view(existing)
        restaurant = db.execute(
            "SELECT 1 FROM actors WHERE id=? AND role='restaurant'",
            (body.restaurant_id,),
        ).fetchone()
        require(restaurant, 404, "NOT_FOUND", "Unknown restaurant")
        customer = db.execute(
            "SELECT * FROM actors WHERE id=? AND role='customer'", (user["sub"],)
        ).fetchone()
        require(customer, 401, "UNAUTHORIZED", "Unknown customer")
        point = body.dropoff or Point(lat=customer["lat"], lng=customer["lng"])
        oid = uid()
        now = time.time()
        db.execute(
            """INSERT INTO orders(id,customer,restaurant,idem,payload,total,lat,lng,status,created,changed)
            VALUES(?,?,?,?,?,?,?,?,'PLACED',?,?)""",
            (
                oid,
                user["sub"],
                body.restaurant_id,
                key,
                payload,
                body.total,
                point.lat,
                point.lng,
                now,
                now,
            ),
        )
        return view(lookup(db, oid))


@router.get("/orders/{id}", tags=["Orders"], response_model=OrderView)
def get_order(id: str, user: User):
    with transaction(False) as db:
        return view(lookup(db, id, user))


NEXT = {
    "PLACED": "ACCEPTED",
    "ACCEPTED": "READY",
    "READY": "PICKED_UP",
    "PICKED_UP": "DELIVERED",
}


@router.post("/orders/{id}/status", tags=["Orders"], response_model=OrderView)
def transition(id: str, body: Change, user: User):
    """Restaurant accepts paid orders and marks READY. Assigned rider picks up and delivers.
    Customer can cancel PLACED. Restaurant or admin can cancel through READY."""
    target = body.status
    with transaction() as db:
        o = lookup(db, id, user)
        current = o["status"]
        if target == "CANCELLED":
            require(
                user["role"] in ("customer", "restaurant", "admin"),
                403,
                "FORBIDDEN",
                "Cannot cancel",
            )
            allowed = (
                ("PLACED",)
                if user["role"] == "customer"
                else ("PLACED", "ACCEPTED", "READY")
            )
            require(
                current in allowed,
                409,
                "INVALID_TRANSITION",
                "Cancellation window closed",
            )
            db.execute("DELETE FROM jobs WHERE order_id=?", (id,))
            db.execute(
                "UPDATE offers SET state='CLOSED' WHERE order_id=? AND state IN ('PENDING','ASSIGNED')",
                (id,),
            )
        else:
            require(
                NEXT.get(current) == target,
                409,
                "INVALID_TRANSITION",
                f"Cannot go from {current} to {target}",
            )
            if target in ("ACCEPTED", "READY"):
                authorize(user, "restaurant", o["restaurant"])
                require(o["paid"], 409, "PAYMENT_REQUIRED", "Payment has not succeeded")
            else:
                authorize(user, "rider", o["rider"])
            if target == "READY":
                db.execute("INSERT INTO jobs VALUES(?,?)", (id, time.time()))
            if target == "DELIVERED":
                db.execute(
                    "UPDATE offers SET state='CLOSED' WHERE order_id=? AND state='ASSIGNED'",
                    (id,),
                )
        db.execute(
            "UPDATE orders SET status=?,changed=? WHERE id=?", (target, time.time(), id)
        )
        return view(lookup(db, id))


def record_payment(event, stamp):
    with transaction() as db:
        now = time.time()
        require(
            abs(now - stamp) <= 300,
            401,
            "STALE_SIGNATURE",
            "Timestamp outside five-minute window",
        )
        require(
            not db.execute(
                "SELECT 1 FROM payments WHERE event=?", (event.id,)
            ).fetchone(),
            409,
            "REPLAY",
            "Event already processed",
        )
        o = lookup(db, event.data.order_id)
        require(
            o["status"] == "PLACED" and not o["paid"],
            409,
            "NOT_PAYABLE",
            "Order is no longer payable",
        )
        require(
            event.data.amount == o["total"],
            409,
            "AMOUNT_MISMATCH",
            "Amount differs from order total",
        )
        db.execute("INSERT INTO payments VALUES(?,?,?)", (event.id, o["id"], now))
        db.execute("UPDATE orders SET paid=? WHERE id=?", (now, o["id"]))
        return {"received": True}


@router.post("/payments/webhook", tags=["Payments"], response_model=PaymentReceipt)
async def payment(
    request: Request,
    event: Payment,
    signature: Annotated[str | None, Header(alias="X-Signature")] = None,
):
    """HMAC-SHA256 over timestamp + '.' + exact request bytes. Replays return 409."""
    match = re.fullmatch(r"t=([0-9]{1,12}),\s*v1=([a-fA-F0-9]{64})", signature or "")
    require(match, 401, "BAD_SIGNATURE", "Missing or malformed signature")
    stamp, digest = match.groups()
    expected = hmac.new(
        webhook_key(), stamp.encode() + b"." + await request.body(), hashlib.sha256
    ).hexdigest()
    require(
        hmac.compare_digest(digest.lower(), expected),
        401,
        "BAD_SIGNATURE",
        "Signature mismatch",
    )
    return await run_in_threadpool(record_payment, event, int(stamp))


@router.post("/riders/{id}/location", tags=["Riders"], response_model=LocationReceipt)
def location(id: str, body: Point, user: User):
    authorize(user, "rider", id)
    limits.check("location", id, 20, 3)
    with transaction() as db:
        return {"seen_at": ping(db, id, body.lat, body.lng)}


@router.get("/riders/{id}/offers", tags=["Riders"], response_model=Offers)
def offers(id: str, user: User):
    authorize(user, "rider", id)
    with transaction(False) as db:
        return {
            "offers": [
                dict(r)
                for r in db.execute(
                    """SELECT id offer_id,order_id,expires-? offered_at,expires expires_at
            FROM offers WHERE rider=? AND state='PENDING' AND expires>? ORDER BY expires""",
                    (OFFER_TTL, id, time.time()),
                )
            ]
        }


@router.post(
    "/riders/{id}/offers/{offerId}/accept", tags=["Riders"], response_model=OrderView
)
def accept(id: str, offerId: str, user: User):
    """Claim the reserved slot before the 30s deadline. An expired claim returns 409."""
    authorize(user, "rider", id)
    with transaction() as db:
        now = time.time()
        offer = db.execute(
            "SELECT * FROM offers WHERE id=? AND rider=?", (offerId, id)
        ).fetchone()
        require(offer, 404, "NOT_FOUND", "Offer not found")
        require(
            offer["state"] == "PENDING" and offer["expires"] > now,
            409,
            "OFFER_CLOSED",
            "Offer expired or closed",
        )
        require(
            db.execute(
                "SELECT 1 FROM fixes WHERE rider=? AND seen>?", (id, now - OFFLINE)
            ).fetchone(),
            409,
            "OFFLINE",
            "Send a fresh location",
        )
        oid = offer["order_id"]
        db.execute("UPDATE offers SET state='ASSIGNED' WHERE id=?", (offerId,))
        updated = db.execute(
            "UPDATE orders SET rider=?,assigned=? WHERE id=? AND rider IS NULL AND status='READY'",
            (id, now, oid),
        )
        require(
            updated.rowcount == 1, 409, "OFFER_CLOSED", "Order is no longer available"
        )
        db.execute("DELETE FROM jobs WHERE order_id=?", (oid,))
        return view(lookup(db, oid))
