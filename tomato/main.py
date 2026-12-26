import logging
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from . import board, dispatch, operations, orders, showcase, support, tracking
from .db import initialize, transaction
from .models import Actors, Failure, Seed
from .security import Problem, actor, enabled, key, limits, require, webhook_key

load_dotenv()
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    key()
    webhook_key()
    initialize()
    stop = threading.Event()
    worker = threading.Thread(
        target=dispatch.work, args=(stop,), daemon=True, name="dispatch"
    )
    app.state.worker = worker
    app.state.city = showcase.City()
    worker.start()
    try:
        yield
    finally:
        await app.state.city.close()
        stop.set()
        worker.join(timeout=12)


app = FastAPI(
    title="Tomato Dispatch",
    version="1.0.0",
    lifespan=lifespan,
    description=(
        "Payments, restaurant workflow, asynchronous rider dispatch and live delivery tracking. "
        "All amounts are integer minor units.\n\n"
        "On an evaluation instance, start with **POST /api/eval/actors**. "
        "Copy a customer token into **Authorize**, then use the restaurant ID and "
        "a new Idempotency-Key to create an order. Switch tokens to change roles."
    ),
    responses={s: {"model": Failure} for s in (401, 403, 404, 409, 422, 429, 503)},
)


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
async def home():
    return FileResponse(
        Path(__file__).with_name("studio") / "index.html",
        headers={"Cache-Control": "no-cache"},
    )


def failure(status, code, message):
    return JSONResponse(
        {"error": {"code": code, "message": message}},
        status_code=status,
        headers={"Retry-After": "1"} if status in (429, 503) else None,
    )


@app.exception_handler(Problem)
async def problem(request, exc):
    return failure(exc.status, exc.code, exc.message)


@app.exception_handler(RequestValidationError)
async def bad_input(request, exc):
    error = exc.errors()[0]
    if error["loc"] == ("header", "X-Signature"):
        return failure(401, "BAD_SIGNATURE", "Missing signature")
    return failure(
        422, "INVALID_INPUT", ".".join(map(str, error["loc"])) + " " + error["msg"]
    )


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    return failure(exc.status_code, "HTTP_ERROR", str(exc.detail))


@app.exception_handler(Exception)
async def unexpected(request, exc):
    log.exception("Unhandled API failure")
    return failure(500, "INTERNAL", "Unexpected server error")


@app.exception_handler(sqlite3.OperationalError)
async def unavailable(request, exc):
    log.exception("Database failure")
    return failure(503, "UNAVAILABLE", "Database temporarily unavailable")


@app.get("/health", tags=["Operations"])
def health():
    with transaction(False) as db:
        due = db.execute("SELECT min(due) FROM jobs").fetchone()[0]
    require(app.state.worker.is_alive(), 503, "WORKER_DOWN", "Dispatch stopped")
    require(
        due is None or time.time() - due < 30,
        503,
        "WORKER_LAG",
        "Oldest dispatch job is over 30 seconds late",
    )
    return {"ok": True, "next_job_at": due}


@app.post("/api/eval/actors", tags=["Evaluation"], response_model=Actors)
def seed(body: Seed, request: Request):
    """Enabled only with ENABLE_EVAL=true. Riders start with a fix at near."""
    require(enabled(), 404, "NOT_FOUND", "Evaluation is disabled")
    limits.check("eval", request.client.host if request.client else "local", 30, 0.5)
    with transaction() as db:
        return {
            role + "s": [
                actor(
                    db,
                    role,
                    body.near.lat,
                    body.near.lng,
                    body.rider_capacity if role == "rider" else 0,
                    evaluation=True,
                )
                for _ in range(getattr(body, role + "s"))
            ]
            for role in ("rider", "restaurant", "customer")
        }


for module in (orders, tracking, support, operations, board):
    app.include_router(module.router, prefix="/api")

app.include_router(showcase.router)
app.mount(
    "/studio", StaticFiles(directory=Path(__file__).with_name("studio")), name="studio"
)
app.mount(
    "/ops",
    StaticFiles(directory=Path(__file__).with_name("web"), html=True),
    name="operations",
)
