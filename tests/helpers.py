"""Helpers shared by the test files: config files, a fake gateway, query strings.

pytest's default "prepend" import mode puts this folder on sys.path, so the test files
import these with `from helpers import ...`.
"""

import asyncio
from urllib.parse import parse_qs, urlsplit

import httpx

from ncp_mcp.client import call


def profile_ini(name="test-pub", access_key="AK", zone=None):
    """One configure section; the zone defaults to the name's suffix (test-pub -> pub)."""
    zone = zone or name.rsplit("-", 1)[1]
    return (f"[{name}]\nncloud_access_key_id = {access_key}\nncloud_secret_access_key = SK\n"
            f"ncloud_zone = {zone}\n")


def point_config(monkeypatch, cfg):
    monkeypatch.setenv("NCP_MCP_CONFIG", str(cfg))


def write_config(monkeypatch, tmp_path, text):
    cfg = tmp_path / "configure"
    cfg.write_text(text, encoding="utf-8")
    point_config(monkeypatch, cfg)
    return cfg


def write_profiles(monkeypatch, tmp_path, *names):
    return write_config(monkeypatch, tmp_path, "".join(profile_ini(n) for n in names))


def mock_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def server_with(monkeypatch, handler):
    """The server module, with every HTTP client it makes talking to `handler`."""
    from ncp_mcp import server

    monkeypatch.setattr(server, "_http", lambda: mock_client(handler))
    return server


def run_call(handler, profile, **kw):
    """client.call against `handler` with `profile`."""

    async def go():
        async with mock_client(handler) as http:
            return await call(http, profile, **kw)

    return asyncio.run(go())


def qs(req):
    """The request's query string as {name: first value}."""
    return {k: v[0] for k, v in parse_qs(urlsplit(str(req.url)).query).items()}
