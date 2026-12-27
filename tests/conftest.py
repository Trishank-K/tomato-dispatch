import httpx
import pytest

from scripts.sandbox import sandbox
from tomato.security import limits


@pytest.fixture
def api(monkeypatch):
    # In-process servers share the limiter and loopback IP across tests.
    monkeypatch.setattr(limits, "buckets", {})
    monkeypatch.setattr(limits, "sweep", 0)
    with sandbox() as base, httpx.Client(base_url=base + "/api", timeout=6) as client:
        yield client
