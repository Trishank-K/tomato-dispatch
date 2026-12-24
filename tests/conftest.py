import httpx
import pytest

from scripts.sandbox import sandbox


@pytest.fixture
def api():
    with sandbox() as base, httpx.Client(base_url=base + "/api", timeout=6) as client:
        yield client
