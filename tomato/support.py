"""Local intent model chooses read-only tools. Only tool output supplies order facts."""

import math
import re
import time
from collections import Counter

from fastapi import APIRouter, Query
from starlette.concurrency import run_in_threadpool

from .assistant import choose
from .models import Answer, Ask, Report
from .security import User, authenticated, authorize, limits
from .tracking import END, owned, snapshot

router = APIRouter()
EXAMPLES = {
    "location": [
        "where is my order",
        "where is my food",
        "where is the rider",
        "track my delivery",
        "show me live location",
        "when will it arrive",
        "what is the eta",
        "what is my order status",
        "is my order ready",
        "how far away is my delivery",
        "where is my driver",
        "check progress",
        "has the courier picked it up",
        "how many minutes until delivery",
        "can I see the current position",
    ],
    "delay": [
        "why is it late",
        "why is my order late",
        "why is the rider delayed",
        "reason for delay",
        "why has my food not arrived yet",
        "why is this taking so long",
        "what is holding up my delivery",
        "it is overdue",
        "still waiting for my order",
        "why is my food so slow",
        "explain the delay",
        "is my order delayed",
        "how late is my order",
        "what is delaying my order",
        "what is the delay on my order",
        "my delivery is past the eta what happened",
        "what caused the holdup",
        "why is the eta increasing",
        "what went wrong with my food",
    ],
}


def words(text):
    return re.findall("[a-z]+", text.lower())


COUNTS = {label: Counter(words(" ".join(rows))) for label, rows in EXAMPLES.items()}
VOCAB = set().union(*COUNTS.values())


def intent(question):
    # Explicit evidence takes precedence over ambiguous bag-of-words scores.
    raw = words(question)
    terms = set(raw)
    late = bool(
        terms
        & {
            "late",
            "delay",
            "delays",
            "delayed",
            "delaying",
            "overdue",
            "slow",
            "holdup",
            "waiting",
            "stuck",
            "behind",
            "longer",
            "missed",
        }
    ) or bool(
        re.search(
            r"taking (?:so |too )?long|past (?:the |my )?eta|holding up|not arrived|what happened|running behind|hasn.t arrived",
            question.lower(),
        )
    )
    tracking = bool(
        terms
        & {
            "where",
            "location",
            "position",
            "status",
            "progress",
            "track",
            "tracking",
            "when",
        }
    )
    if late:
        return "both" if tracking or ("eta" in terms and "and" in terms) else "delay"
    if tracking or "how long until" in question.lower():
        return "location"
    tokens = [t for t in raw if t in VOCAB]
    if not terms & {
        "why",
        "eta",
        "arrive",
        "ready",
        "minutes",
        "far",
        "picked",
        "long",
        "wrong",
        "arrived",
        "time",
        "now",
        "happened",
    }:
        return "unknown"
    # Multinomial naive Bayes with Laplace smoothing and equal class priors.

    def score(label):
        counts = COUNTS[label]
        return sum(
            math.log((counts[t] + 1) / (counts.total() + len(VOCAB))) for t in tokens
        )

    return max(COUNTS, key=score)


def classify_delay(db, o, state, now):
    age = int(now - o["changed"])
    if o["status"] in END:
        return "COMPLETE", "The order is closed."
    if not o["paid"]:
        return "PAYMENT_PENDING", "Payment has not been confirmed."
    if o["status"] == "PLACED" and now - o["paid"] >= 120:
        return (
            "AWAITING_RESTAURANT",
            "The restaurant has not yet accepted the paid order.",
        )
    if o["status"] == "ACCEPTED" and age >= 1200:
        return (
            "PREPARATION",
            "The restaurant has not marked the order ready after 20 minutes.",
        )
    if o["status"] == "READY" and not o["rider"]:
        if db.execute(
            "SELECT 1 FROM dead_letters WHERE order_id=?", (o["id"],)
        ).fetchone():
            return "DISPATCH_FAILURE", "Dispatch needs operator assistance."
        if o["recovered_at"] is not None:
            offered = db.execute(
                """SELECT 1 FROM offers WHERE order_id=? AND state='PENDING' AND expires>?""",
                (o["id"], now),
            ).fetchone()
            if offered:
                return (
                    "AWAITING_REPLACEMENT",
                    "The previous rider stopped reporting before pickup. A replacement offer is awaiting a response.",
                )
            return (
                "RIDER_REASSIGNMENT",
                "The previous rider stopped reporting before pickup. We are looking for a replacement.",
            )
        if age >= 30:
            return "DISPATCH", "No rider has accepted after 30 seconds."
    if o["rider"]:
        if not state["online"]:
            return (
                "LOCATION_STALE",
                "A current rider location is unavailable. The cause is unknown.",
            )
        if o["status"] == "READY" and now - o["assigned"] >= 900:
            return "PICKUP", "Pickup has not been confirmed after 15 minutes."
        if o["status"] == "PICKED_UP" and age >= 1800:
            return (
                "IN_TRANSIT",
                "Delivery has not been confirmed after 30 minutes in transit.",
            )
    return "NO_SIGNAL", "There is no confirmed delay reason in the order data."


def run_tools(db, order_id, user, label):
    """Resolve only allowlisted functions, all bound to the authenticated order."""
    results = {}
    now = time.time()
    tools = {
        "get_order": lambda: owned(db, order_id, user),
        "get_tracking": lambda: snapshot(db, results["get_order"], now),
        "classify_delay": lambda: classify_delay(
            db, results["get_order"], results["get_tracking"], now
        ),
    }
    plan = ["get_order", "get_tracking"]
    if label in ("delay", "both"):
        plan.append("classify_delay")
    for name in plan:
        results[name] = tools[name]()
    return results


@router.post("/support/ask", tags=["Support"], response_model=Answer)
async def ask(body: Ask, user: User):
    """Authorize before model selection, then revalidate and execute tools on fresh data."""
    limits.check("ask", user["sub"], 30, 2)

    def preflight():
        with authenticated(user) as db:
            owned(db, body.order_id, user)

    await run_in_threadpool(preflight)
    label, planner = await choose(body.question, intent(body.question))
    return await run_in_threadpool(answer_from_tools, body, user, label, planner)


def answer_from_tools(body, user, label, planner):
    with authenticated(user) as db:
        if label == "unknown":
            order = owned(db, body.order_id, user)
            return {
                "answer": "I can check your delivery status, ETA or reasons for a delay. Which would you like?",
                "intent": label,
                "planner": planner,
                "tools": ["get_order"],
                "delay_reason": None,
                "order_id": order["id"],
                "status": order["status"],
                "paid": bool(order["paid"]),
                "rider_id": order["rider"],
                "location": None,
                "online": None,
                "eta_seconds": None,
            }
        results = run_tools(db, body.order_id, user, label)
        state = results["get_tracking"]
        reason = None
        answer = f"Order {body.order_id} is {state['status']}."
        if "classify_delay" in results:
            reason, detail = results["classify_delay"]
            answer += " " + detail
        if state["location"]:
            loc = state["location"]
            answer += f" Last rider fix ({loc['lat']:.5f}, {loc['lng']:.5f}). Estimated delivery in {math.ceil(state['eta_seconds'] / 60)} min."
        elif state["status"] not in END:
            answer += (
                " No rider assigned yet."
                if not state["rider_id"] and not results["get_order"]["recovered_at"]
                else " No rider currently assigned."
                if not state["rider_id"]
                else " No fresh rider location."
            )
            answer += " ETA unavailable."
        return dict(
            answer=answer,
            intent=label,
            planner=planner,
            tools=list(results),
            delay_reason=reason,
            **state,
        )


@router.get("/admin/delays", tags=["Support"], response_model=Report)
def delays(user: User, limit: int = Query(100, ge=1, le=500)):
    """Group the oldest open orders by observable delay signal."""
    authorize(user, "admin")
    with authenticated(user) as db:
        rows = db.execute(
            """SELECT * FROM orders WHERE status NOT IN ('CANCELLED','DELIVERED')
            ORDER BY created LIMIT ?""",
            (limit,),
        )
        now = time.time()
        data = [
            {
                "order_id": o["id"],
                "reason": classify_delay(db, o, snapshot(db, o, now), now)[0],
            }
            for o in rows
        ]
        return {"counts": Counter(o["reason"] for o in data), "orders": data}
