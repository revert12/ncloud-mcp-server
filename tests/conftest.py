"""Test-wide guards: no test may reach the network, sleep between retries, or see the
caller's NCP settings.

Every test talks to a fake gateway (httpx.MockTransport). If a test ever builds a real
client (for example the shared client in server.py), its transport fails here instead of
sending a signed request to NCP. Shared helpers live in helpers.py.
"""

import httpx
import pytest

from ncp_mcp import client

ENV = ("NCLOUD_ACCESS_KEY", "NCLOUD_SECRET_KEY", "NCLOUD_ZONE", "NCP_ALLOW_WRITE",
       "NCP_WRITE_ALLOWLIST", "NCP_MCP_EXTRA_SERVICES", "NCP_MCP_AUDIT_LOG", "NCP_MCP_CONFIG")


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch):
    async def refuse_async(self, request):
        raise AssertionError(f"real network request in a test: {request.method} {request.url.host}")

    def refuse(self, request):
        raise AssertionError(f"real network request in a test: {request.method} {request.url.host}")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse_async)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    async def _nosleep(_):
        return None

    monkeypatch.setattr(client, "_sleep", _nosleep)
    for v in ENV:
        monkeypatch.delenv(v, raising=False)
