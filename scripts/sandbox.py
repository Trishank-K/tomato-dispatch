"""Run an isolated instance on a kernel-selected loopback port for HTTP tests."""

import gc
import multiprocessing
import os
import secrets
import socket
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import uvicorn

from tomato.db import close_connection
from tomato.main import app

TEST_SECRET = "whsec_aiopen_r2_test"


def serve(sock, started, stopped):
    server = uvicorn.Server(
        uvicorn.Config(
            app, access_log=False, log_level="warning", timeout_graceful_shutdown=3
        )
    )
    thread = threading.Thread(
        target=server.run, kwargs={"sockets": [sock]}, daemon=True
    )
    thread.start()
    while thread.is_alive() and not server.started:
        time.sleep(0.01)
    if server.started:
        started.set()
        stopped.wait()
        server.should_exit = True
        thread.join(15)


@contextmanager
def sandbox(isolate=False, port=0, model=""):
    with (
        tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp,
        socket.socket() as sock,
        patch.dict(
            os.environ,
            JWT_SECRET=secrets.token_urlsafe(48),
            WEBHOOK_SECRET=TEST_SECRET,
            DATABASE_PATH=str(Path(tmp) / "sandbox.sqlite"),
            ENABLE_EVAL="true",
            SUPPORT_MODEL=model,
        ),
    ):
        sock.bind(("127.0.0.1", port))
        ctx = multiprocessing.get_context("spawn") if isolate else threading
        started, stopped = ctx.Event(), ctx.Event()
        runner = ctx.Process if isolate else ctx.Thread
        worker = runner(target=serve, args=(sock, started, stopped), daemon=True)
        worker.start()
        try:
            if not started.wait(15):
                raise TimeoutError("Sandbox startup timeout")
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            stopped.set()
            worker.join(20)
            close_connection()
            gc.collect()
