import asyncio
import hashlib
import hmac
import json
import re
import time
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool

from . import dispatch, live
from .db import OFFER_TTL, OFFLINE, available, changed, enqueue, ping, transaction, uid
from .models import (
    Change,
    Create,
    LocationPing,
    LocationReceipt,
    Menu,
    Offers,
    OrderView,
    Payment,
    PaymentReceipt,
    Point,
    TimedOffers,
)
from .routing import distance
from .security import (
    Problem,
    User,
    authenticated,
    authorize,
    enabled,
    limits,
    require,
    webhook_key,
)

router = APIRouter()


def lookup(db, oid, user=None):
    order = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    require(order, 404, "NOT_FOUND", "Order not found")
    if user and user["role"] != "admin":
        role = user["role"]
        if role == "rider":
            require(
                order["status"] in ("READY", "PICKED_UP"),
                403,
                "FORBIDDEN",
                "Delivery access ended",
            )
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
        "items": json.loads(o["priced_items"] or "[]"),
    }


@router.put("/restaurants/{id}/menu", tags=["Orders"], response_model=Menu)
def replace_menu(id: str, body: Menu, user: User):
    """Replace the authenticated restaurant's price list in minor units."""
    authorize(user, "restaurant", id)
    with authenticated(user, write=True) as db:
        db.execute("DELETE FROM menu WHERE restaurant=?", (id,))
        db.executemany(
            "INSERT INTO menu VALUES(?,?,?)",
            ((id, item, price) for item, price in body.prices.items()),
        )
    return body


@router.get("/restaurants/{id}/menu", tags=["Orders"], response_model=Menu)
def menu(id: str, user: User):
    with authenticated(user) as db:
        prices = dict(
            db.execute("SELECT name,price FROM menu WHERE restaurant=?", (id,))
        )
        require(prices, 404, "NOT_FOUND", "No published menu")
        return {"prices": prices}


def price_order(db, body, allow_quote):
    prices = dict(
        db.execute(
            "SELECT name,price FROM menu WHERE restaurant=?", (body.restaurant_id,)
        )
    )
    quoted = allow_quote and not prices
    require(
        quoted or (prices and body.items),
        422,
        "MENU_REQUIRED",
        "Order from the restaurant's published menu",
    )
    # Menu-less evaluation clients can quote the whole basket without unit prices.
    if quoted and body.total is not None and all(i.price is None for i in body.items):
        return body.total, json.dumps([i.model_dump() for i in body.items])
    items = []
    for item in body.items:
        price = item.price if quoted else prices.get(item.name)
        require(price, 422, "UNKNOWN_ITEM", "Missing price or unknown menu item")
        require(item.price in (None, price), 409, "PRICE_CHANGED", "Refresh the menu")
        items.append({**item.model_dump(), "price": price})
    total = sum(i["quantity"] * i["price"] for i in items) if items else body.total
    require(total and 0 < total <= 10**10, 422, "INVALID_INPUT", "Invalid total")
    require(body.total in (None, total), 409, "PRICE_CHANGED", "Refresh the menu")
    return total, json.dumps(items)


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
    """Submit menu items. Only menu-less evaluation actors can submit a mock total."""
    authorize(user, "customer")
    payload = body.model_dump_json()
    with authenticated(user, write=True) as db:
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
            "SELECT evaluation FROM actors WHERE id=? AND role='restaurant' AND disabled=0",
            (body.restaurant_id,),
        ).fetchone()
        require(restaurant, 404, "NOT_FOUND", "Unknown restaurant")
        customer = db.execute(
            "SELECT * FROM actors WHERE id=? AND role='customer'", (user["sub"],)
        ).fetchone()
        require(customer, 401, "UNAUTHORIZED", "Unknown customer")
        total, items = price_order(
            db, body, enabled() and restaurant["evaluation"] and customer["evaluation"]
        )
        point = body.dropoff or Point(lat=customer["lat"], lng=customer["lng"])
        oid = uid()
        now = time.time()
        db.execute(
            """INSERT INTO orders(id,customer,restaurant,idem,payload,total,lat,lng,status,created,changed,priced_items)
            VALUES(?,?,?,?,?,?,?,?,'PLACED',?,?,?)""",
            (
                oid,
                user["sub"],
                body.restaurant_id,
                key,
                payload,
                total,
                point.lat,
                point.lng,
                now,
                now,
                items,
            ),
        )
        return view(lookup(db, oid))


@router.get("/orders/{id}", tags=["Orders"], response_model=OrderView)
def get_order(id: str, user: User):
    with authenticated(user) as db:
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
    with authenticated(user, write=True) as db:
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
            db.execute("DELETE FROM dead_letters WHERE order_id=?", (id,))
            if o["paid"] is not None:
                request_refund(db, id, time.time())
            released = db.execute(
                "UPDATE offers SET state='CLOSED' WHERE order_id=? AND state IN ('PENDING','ASSIGNED') RETURNING rider",
                (id,),
            ).fetchone()
            if released:
                available(db, released[0], time.time())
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
                enqueue(db, id, time.time())
            if target == "DELIVERED":
                db.execute(
                    "UPDATE offers SET state='CLOSED' WHERE order_id=? AND state='ASSIGNED'",
                    (id,),
                )
        now = time.time()
        db.execute(
            """UPDATE orders SET status=?,changed=?,ready_at=CASE WHEN ?='READY' THEN ? ELSE ready_at END WHERE id=?""",
            (target, now, target, now, id),
        )
        if target in ("PICKED_UP", "DELIVERED"):
            available(db, o["rider"], time.time())
        changed(id, o["rider"])
        return view(lookup(db, id))


def request_refund(db, oid, now):
    db.execute(
        "INSERT INTO refund_requests(order_id,requested_at) VALUES(?,?)", (oid, now)
    )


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
            o["status"] in ("PLACED", "CANCELLED")
            and o["paid"] is None
            and not db.execute(
                "SELECT 1 FROM payments WHERE order_id=?", (o["id"],)
            ).fetchone(),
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
        if o["status"] == "PLACED":
            db.execute("UPDATE orders SET paid=? WHERE id=?", (now, o["id"]))
            changed(o["id"])
            return {"received": True}
        # The provider captured funds after cancellation. Record the receipt
        # and refund together, without applying payment to a terminal order.
        request_refund(db, o["id"], now)
    raise Problem(409, "NOT_PAYABLE", "Order cancelled. Refund requested")


class SignedWebhook(APIRoute):
    """Authenticate the original bytes before FastAPI parses the payment body."""

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def verified(request: Request):
            signatures = request.headers.getlist("X-Signature")
            match = len(signatures) == 1 and re.fullmatch(
                r"t=([0-9]{1,12}),\s*v1=([a-fA-F0-9]{64})", signatures[0]
            )
            require(match, 401, "BAD_SIGNATURE", "Missing or malformed signature")
            stamp, digest = match.groups()
            expected = hmac.new(
                webhook_key(),
                stamp.encode() + b"." + await request.body(),
                hashlib.sha256,
            ).hexdigest()
            require(
                hmac.compare_digest(digest.lower(), expected),
                401,
                "BAD_SIGNATURE",
                "Signature mismatch",
            )
            request.state.payment_stamp = int(stamp)
            return await handle(request)

        return verified


payments = APIRouter(route_class=SignedWebhook)


@payments.post("/payments/webhook", tags=["Payments"], response_model=PaymentReceipt)
def payment(
    request: Request,
    event: Payment,
    _signature: Annotated[str, Header(alias="X-Signature")],
):
    """HMAC-SHA256 over timestamp + '.' + exact request bytes. Replays return 409."""
    return record_payment(event, request.state.payment_stamp)


router.include_router(payments)


@router.post("/riders/{id}/location", tags=["Riders"], response_model=LocationReceipt)
def location(id: str, body: LocationPing, user: User):
    authorize(user, "rider", id)
    limits.check("location", id, 20, 3)
    with authenticated(user, write=True) as db:
        seen, stale = ping(db, id, body.lat, body.lng, body.seq)
        if stale is not None:
            raise Problem(
                409, "STALE_LOCATION", f"Send a sequence greater than {stale}"
            )
        return {"seen_at": seen}


@router.get("/riders/{id}/offers", tags=["Riders"], response_model=Offers | TimedOffers)
async def rider_offers(
    id: str,
    user: User,
    request: Request,
    timing: bool = False,
    wait: Annotated[
        int, Query(ge=0, le=10, description="Seconds to wait for a pending offer")
    ] = 0,
):
    """Return immediately by default. Idle riders can wait up to ten seconds."""
    authorize(user, "rider", id)
    if not wait:
        return await run_in_threadpool(offers, id, user, timing)
    deadline = time.monotonic() + wait
    with live.watch_offers(id) as event:
        while True:
            event.clear()
            result = await run_in_threadpool(offers, id, user, timing)
            remaining = deadline - time.monotonic()
            if result["offers"] or remaining <= 0 or await request.is_disconnected():
                return result
            # Re-read for external workers and token revocation. No DB transaction
            # or worker thread is held while the rider waits.
            try:
                await asyncio.wait_for(event.wait(), min(2, remaining))
            except TimeoutError:
                pass


def offers(id: str, user: User, timing: bool = False):
    authorize(user, "rider", id)
    with authenticated(user) as db:
        return {
            "offers": [
                dict(r)
                if timing
                else {"offer_id": r["offer_id"], "order_id": r["order_id"]}
                for r in db.execute(
                    """SELECT id offer_id,order_id,expires-? offered_at,expires expires_at
            FROM offers WHERE rider=? AND state='PENDING' AND expires>? ORDER BY expires""",
                    (OFFER_TTL, id, time.time()),
                )
            ]
        }


def pending_offer(db, rider, offer_id, now):
    offer = db.execute(
        """SELECT f.*,t.radius_km FROM offers f LEFT JOIN offer_terms t ON t.offer_id=f.id
        WHERE f.id=? AND f.rider=?""",
        (offer_id, rider),
    ).fetchone()
    require(offer, 404, "NOT_FOUND", "Offer not found")
    require(
        offer["state"] == "PENDING" and offer["expires"] > now,
        409,
        "OFFER_CLOSED",
        "Offer expired or closed",
    )
    return offer


def release_offer(db, offer, now, reason):
    db.execute("UPDATE offers SET state='CLOSED' WHERE id=?", (offer["id"],))
    db.execute(
        "UPDATE offer_terms SET closed_reason=? WHERE offer_id=?", (reason, offer["id"])
    )
    db.execute("DELETE FROM jobs WHERE order_id=?", (offer["order_id"],))
    enqueue(db, offer["order_id"], now)
    available(db, offer["rider"], now)


@router.post("/riders/{id}/offers/{offerId}/reject", tags=["Riders"])
def reject(id: str, offerId: str, user: User):
    """Release a pending offer and immediately wake dispatch."""
    authorize(user, "rider", id)
    with authenticated(user, write=True) as db:
        now = time.time()
        offer = pending_offer(db, id, offerId, now)
        release_offer(db, offer, now, "REJECTED")
        return {"rejected": offerId, "order_id": offer["order_id"]}


def claim_conflict(db, offer, now):
    rider = offer["rider"]
    fix = db.execute("SELECT * FROM fixes WHERE rider=?", (rider,)).fetchone()
    if not fix or fix["seen"] <= now - OFFLINE:
        return Problem(409, "OFFLINE", "Send a fresh location")
    job = db.execute(
        """SELECT a.lat,a.lng,o.lat dest_lat,o.lng dest_lng
        FROM orders o JOIN actors a ON a.id=o.restaurant WHERE o.id=?""",
        (offer["order_id"],),
    ).fetchone()
    radius = offer["radius_km"] or dispatch.BASE_KM
    if distance(fix["lat"], fix["lng"], job["lat"], job["lng"]) > radius:
        return Problem(409, "OUT_OF_RANGE", "Rider left the pickup radius")
    others = [row for row in dispatch.load(db, rider) if row["id"] != offer["order_id"]]
    if not dispatch.compatible(others, job, fix):
        return Problem(409, "ROUTE_CHANGED", "Batch would exceed the detour limit")
    return None


@router.post(
    "/riders/{id}/offers/{offerId}/accept", tags=["Riders"], response_model=OrderView
)
def accept(id: str, offerId: str, user: User):
    """Recheck freshness, pickup radius and route under the reservation lock."""
    authorize(user, "rider", id)
    with authenticated(user, write=True) as db:
        now = time.time()
        offer = pending_offer(db, id, offerId, now)
        conflict = claim_conflict(db, offer, now)
        if conflict:
            release_offer(db, offer, now, conflict.code)
        else:
            return assign(db, offer, now)
    # The 409 must not roll back the release or the dispatch wakeup.
    raise conflict


def assign(db, offer, now):
    id, offerId = offer["rider"], offer["id"]
    oid = offer["order_id"]
    db.execute("UPDATE offers SET state='ASSIGNED' WHERE id=?", (offerId,))
    updated = db.execute(
        "UPDATE orders SET rider=?,assigned=? WHERE id=? AND rider IS NULL AND status='READY'",
        (id, now, oid),
    )
    require(updated.rowcount == 1, 409, "OFFER_CLOSED", "Order is no longer available")
    db.execute("DELETE FROM jobs WHERE order_id=?", (oid,))
    changed(oid, id)
    return view(lookup(db, oid))
