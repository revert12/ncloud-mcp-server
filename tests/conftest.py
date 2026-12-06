"""Test-wide guard: no test may reach the network.

Every test talks to a fake gateway (httpx.MockTransport). If a test ever builds a real
client (for example the shared client in server.py), its transport fails here instead of
sending a signed request to NCP.
"""

import httpx
import pytest


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch):
    async def refuse_async(self, request):
        raise AssertionError(f"real network request in a test: {request.method} {request.url.host}")

    def refuse(self, request):
        raise AssertionError(f"real network request in a test: {request.method} {request.url.host}")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse_async)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
