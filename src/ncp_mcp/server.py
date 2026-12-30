"""MCP server entry point (stdio).

HTTP clients: read requests (ncp_read, ncp_profiles verify) share one httpx.AsyncClient for
the server's lifetime (opened in the MCP lifespan), so they reuse its TLS connections instead
of paying client setup and a new TCP/TLS handshake per tool call. A read that hits a
keep-alive connection the gateway has closed in the meantime fails in transport and is
retried (client._send retries reads on transport errors).

ncp_write always opens a new client, and with it a new connection. A write is never retried,
and a reused connection that turns out to be closed fails with RemoteProtocolError or
ReadError - which, after the request may have been sent, is reported as "may or may not have
been applied". A fresh connection keeps that report for real failures; one extra handshake per
write is negligible next to the human approval a write needs.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import inspect
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

import httpx
import pydantic_core
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations

from . import __version__, audit, docs, endpoints, guard
from .client import MAX_RESULT_CHARS, TIMEOUT, CallError, SendError, call, log_internal
from .config import DEFAULT_PATH, LoadResult, Profile, load_profiles

MAX_CALLS = 50
MIN_ITEM_CHARS = 5_000  # floor per call, so a 50-call request still says something useful

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=True)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True)
# Reads the packaged docs spec only: no network, no credentials.
DOCS = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)

# Valid profile names are fixed into the tool schema at startup (restart to pick up changes).
_STARTUP = load_profiles()
PROFILE_NAMES: tuple[str, ...] = tuple(sorted(_STARTUP.profiles))
ProfileName = Literal[PROFILE_NAMES] if PROFILE_NAMES else str  # type: ignore[valid-type]

_profiles_hint = ", ".join(PROFILE_NAMES) if PROFILE_NAMES else "(none configured)"


def _http() -> httpx.AsyncClient:  # patched in tests
    return httpx.AsyncClient(timeout=TIMEOUT)


_shared: httpx.AsyncClient | None = None  # set while the server runs (see _lifespan)


def _warm_docs() -> None:
    """Load the docs spec and build its search index (about 70-170 ms, done once)."""
    # A damaged spec is reported by ncp_search_docs itself.
    with contextlib.suppress(Exception):
        docs.search("server instance list")


@asynccontextmanager
async def _lifespan(_app: Any) -> AsyncIterator[None]:
    """Open the shared read client when the server starts; close it when it stops.

    The docs search index is built in a worker thread once the server runs, instead of at
    import (which would add its cost to every start, about 6% of a 1.2 s start, even in
    sessions that never search) or on the first ncp_search_docs call (which would wait for it).
    """
    global _shared
    try:
        _shared = _http()
    except Exception:  # noqa: BLE001 - each read then tries again and reports why it failed
        _shared = None
    warm = asyncio.ensure_future(asyncio.to_thread(_warm_docs))
    try:
        yield None
    finally:
        http, _shared = _shared, None
        try:
            if http is not None:
                await http.aclose()
        finally:
            await warm  # at most one index build; leaves no thread running past the server


@asynccontextmanager
async def _reads() -> AsyncIterator[httpx.AsyncClient]:
    """The client for read requests: the shared one while the server runs, else a new one."""
    if _shared is not None:
        yield _shared
        return
    async with _new_client() as http:
        yield http


def _new_client() -> httpx.AsyncClient:
    """A new HTTP client; a failure to create it becomes a CallError (see _client_error)."""
    try:
        return _http()
    except Exception as exc:  # noqa: BLE001
        raise CallError(_client_error(exc)) from None


def _client_error(exc: Exception) -> str:
    # httpx raises ImportError with a fixed install hint (SOCKS proxy without socksio). Other
    # messages may quote a proxy URL, which can hold a password: only the type is shown.
    detail = str(exc) if isinstance(exc, ImportError) else type(exc).__name__
    return (f"cannot create the HTTP client: {detail}. Check the proxy settings "
            "(HTTPS_PROXY, HTTP_PROXY, ALL_PROXY); a SOCKS proxy needs the httpx[socks] extra.")


mcp = MCPServer(
    "ncloud-mcp-server",
    version=__version__,
    lifespan=_lifespan,
    instructions=(
        "NAVER Cloud Platform (Ncloud) API access through signed generic calls. "
        f"Credential profiles (name ends with its zone pub/gov/fin): {_profiles_hint}. "
        "When more than one profile exists, every call must name its profile; pick the one that "
        "matches the account the user is asking about and ask the user if unsure. "
        "ncp_profiles(verify=true) shows which NCP account/user each key really belongs to. "
        "Shared-gateway services use <zone gateway>/<service>/v2/<action> "
        "(pub: https://ncloud.apigw.ntruss.com) "
        "(e.g. service='vserver', action='getServerInstanceList'); responseFormatType=json "
        "is added automatically. List parameters are passed as JSON arrays and are "
        "expanded to name.1, name.2. ncp_read runs 1-50 read-only calls at once. "
        "ncp_write exists only when the server is started with NCP_ALLOW_WRITE=true. "
        "Use 'fields' to keep only the columns you need from large list responses "
        "(add table=true for columns/rows). "
        "Unsure of an action or its parameters? ncp_search_docs, then ncp_get_doc (offline)."
    ),
)


ToolFn = Callable[..., Awaitable[dict[str, Any]]]


def _tool(annotations: ToolAnnotations) -> Callable[[ToolFn], ToolFn]:
    """Register a tool whose text content is compact JSON.

    The SDK would serialize a returned dict with indent=2. The registered wrapper returns the
    same JSON without indentation (no other change to the text) and the dict itself as
    structured content. Annotated[CallToolResult, dict[str, Any]] keeps the output schema of
    a plain dict return. The module keeps the undecorated function, which returns the dict.
    """

    def register(fn: ToolFn) -> ToolFn:
        @functools.wraps(fn)
        async def tool(*args: Any, **kwargs: Any) -> CallToolResult:
            out = await fn(*args, **kwargs)
            text = pydantic_core.to_json(out, fallback=str).decode()
            return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=out)

        sig = inspect.signature(fn, eval_str=True)
        tool.__signature__ = sig.replace(  # type: ignore[attr-defined]
            return_annotation=Annotated[CallToolResult, dict[str, Any]])
        mcp.tool(annotations=annotations)(tool)
        return fn

    return register


def _check_profile(profile: Any) -> None:
    """A profile argument is a non-empty string, or absent (None)."""
    if profile is not None and (not isinstance(profile, str) or not profile.strip()):
        raise CallError("profile must be a non-empty string (a profile name from ncp_profiles)")


def _pick(profile: str | None, res: LoadResult | None = None) -> Profile:
    """Resolve a profile. Pass ``res`` to reuse one config read (ncp_read does)."""
    _check_profile(profile)
    if res is None:
        res = load_profiles()
    usable = res.profiles
    if profile:
        if profile in usable:
            return usable[profile]
        bad = next((p for p in res.problems if p["name"] == profile), None)
        if bad:
            raise CallError(f"profile '{profile}' is disabled: {bad['error']}")
        raise CallError(f"unknown profile '{profile}'. available: {sorted(usable)}")
    if len(usable) == 1:
        return next(iter(usable.values()))
    if not usable:
        detail = f" problems: {res.problems}" if res.problems else ""
        where = res.path or f"{DEFAULT_PATH} (or the file NCP_MCP_CONFIG names)"
        raise CallError(
            f"no usable credential profile (see ncp_profiles). Configure {where} "
            "or NCLOUD_ACCESS_KEY/NCLOUD_SECRET_KEY/NCLOUD_ZONE." + detail
        )
    raise CallError(
        f"profile is required when several profiles exist. available: {sorted(usable)}"
    )


# A write whose outcome cannot be told from the answer: NCP may have applied it.
_MAY_BE_APPLIED = ("the request may or may not have been applied by NCP. "
                   "Check the resource state before sending it again.")
# Gateway errors that can come after the service received the request (502 bad gateway,
# 504 gateway timeout): the write may have been applied although the status is an error.
_GATEWAY_UNSURE = frozenset({502, 504})


def _unexpected(exc: Exception) -> dict[str, Any]:
    # Never echo request details: only the exception type (stderr gets where it was raised).
    log_internal(exc)
    return {"error": f"internal error ({type(exc).__name__}); the request was not completed"}


async def _write(profile: str | None, service: Any, action: Any, method: Any, params: Any,
                 body: Any) -> dict[str, Any]:
    """Run one ncp_write call on a new connection (see the module docstring) and audit it."""
    picked: Profile | None = None
    target = f"{service}:{action}" if isinstance(service, str) and isinstance(action, str) else None
    status: int | None = None
    request_id: str | None = None
    outcome = "rejected"  # until a request is sent

    def log() -> str | None:
        return audit.record(
            profile=picked.name if picked else profile, zone=picked.zone if picked else None,
            method=method, target=target, params=params, body=body, status=status,
            request_id=request_id, result=outcome,
        )

    try:
        picked = _pick(profile)
        async with _new_client() as http:
            out = await call(http, picked, service, action, method, params, body,
                             paginate=False, mode="write")
        status = out["status"]
        target = out["request"].split(" ", 1)[1].removeprefix("https://")
        request_id = audit.request_id(out.get("data", out.get("error")))
        outcome = "ok" if status < 400 else "error"
        if status in _GATEWAY_UNSURE:
            outcome = "unknown"
            out["warning"] = f"HTTP {status} from the API gateway: {_MAY_BE_APPLIED}"
    except SendError as exc:
        out = {"error": str(exc)}
        target = exc.target
        outcome = "unknown" if exc.maybe_applied else "error"
    except CallError as exc:
        out = {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - keep the MCP server alive
        log_internal(exc)
        # It may have failed after sending (e.g. while shaping the answer).
        out = {"error": f"internal error ({type(exc).__name__}); {_MAY_BE_APPLIED}"}
        outcome = "unknown"
    except BaseException:
        # Cancelled (or the process is stopping) while the request may be in flight: record it
        # before the call unwinds, or the log would miss a write NCP may have applied.
        outcome = "unknown"
        log()
        raise
    warning = log()
    if warning:
        out["audit_warning"] = warning
    return out


@_tool(READ_ONLY)
async def ncp_profiles(verify: bool = False) -> dict[str, Any]:
    """List usable credential profiles, disabled profiles with the reason, and whether writes are enabled.

    Secrets are never returned. With verify=true (NCP STS, all zones), each usable
    profile is checked against NCP STS (GET /api/v1/caller-identity) and the key owner's
    account id, login alias and user type (Customer = main account, Sub = sub account, Role)
    are shown.
    """
    try:
        res = load_profiles()
    except Exception as exc:  # noqa: BLE001 - keep the MCP server alive
        return _unexpected(exc)
    out: dict[str, Any] = {
        "version": __version__,
        "write_allowed": guard.write_allowed(),
        "source": res.source,
        "profiles": [p.public_view() for p in res.profiles.values()],
        "disabled": res.problems,
    }
    warnings = (res.warnings + endpoints.extra_services_problems()
                + guard.write_allowlist_problems())
    if warnings:
        out["config_warnings"] = warnings
    if set(res.profiles) != set(PROFILE_NAMES):
        out["note"] = "profiles changed since startup; restart the MCP server to refresh the tool schema"
    if verify and res.profiles:

        async def who(http: httpx.AsyncClient, p: Profile) -> dict[str, Any]:
            if "sts" not in endpoints.allowed_services(p.zone):
                return {"error": f"verify not available in this zone ({p.zone}): NCP STS "
                                 "is not on this zone's service list"}
            try:
                r = await call(http, p, "sts", "/caller-identity", paginate=False)
            except CallError as exc:
                return {"error": str(exc)}
            except Exception as exc:  # noqa: BLE001
                return _unexpected(exc)
            if r["status"] >= 400:
                return {"error": {"status": r["status"], "body": r.get("error")}}
            d = r.get("data")
            if not isinstance(d, dict) or d.get("id") in (None, ""):
                kind = ("an empty body" if d in ("", None) else "a body that is not JSON"
                        if isinstance(d, str) else f"a JSON {type(d).__name__}"
                        if not isinstance(d, dict) else "a JSON object without 'id'")
                return {"error": f"unexpected STS response (HTTP {r['status']}): {kind}; "
                                 "the key owner could not be confirmed"}
            return {k: d.get(k) for k in ("id", "loginAlias", "userType")}

        try:
            async with _reads() as http:
                ids = await asyncio.gather(*(who(http, p) for p in res.profiles.values()))
        except CallError as exc:
            ids = [{"error": str(exc)}] * len(res.profiles)
        except Exception as exc:  # noqa: BLE001
            ids = [_unexpected(exc)] * len(res.profiles)
        for view, ident in zip(out["profiles"], ids):
            view["identity"] = ident
    return out


@_tool(DOCS)
async def ncp_search_docs(
    query: str, zone: Literal["pub", "gov", "fin"] | None = None, service: str | None = None
) -> dict[str, Any]:
    """Find an Ncloud API action by name or words (English or Korean). Offline, no credentials.

    Returns up to 10 matches (service, action, method, title, zones). An exact action name
    ranks first. Next: ncp_get_doc for its parameters.

    Args:
        query: 'getServerInstanceList', 'load balancer listener' or '서버 인스턴스 목록'.
        zone: Only this zone.
        service: Only this service key, e.g. 'vserver'.
    """
    try:
        return docs.search(query, zone, service)
    except docs.DocsError as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - keep the MCP server alive
        return _unexpected(exc)


@_tool(DOCS)
async def ncp_get_doc(
    service: str, action: str, zone: Literal["pub", "gov", "fin"] | None = None
) -> dict[str, Any]:
    """Show an action's method, parameters and guide page. Offline, no credentials.

    One line per parameter: 'name* Type @location in [values] =default' (* required,
    ? conditional). 'call:' names the tool that runs it (ncp_read or ncp_write).
    'guide' links each zone's page, which has the descriptions.

    Args:
        service: Service key, e.g. 'vserver'.
        action: Action from ncp_search_docs, e.g. 'getServerInstanceList' or '/sub-accounts';
            a concrete path like '/clusters/abc/kubeconfig' also works.
        zone: Only this zone.
    """
    try:
        return docs.get(service, action, zone)
    except docs.DocsError as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - keep the MCP server alive
        return _unexpected(exc)


@_tool(READ_ONLY)
async def ncp_read(
    calls: list[dict[str, Any]], profile: ProfileName | None = None
) -> dict[str, Any]:
    """Run 1 to 50 read-only Ncloud API calls (get*/list*/describe*/... or REST GET) with request signing.

    Calls run concurrently (5 requests at a time by default) and results keep the input
    order. Failures are reported per item and do not stop the others.

    Each item of 'calls' takes:
        service: Allowlisted Ncloud service key, e.g. 'vserver', 'vpc', 'vloadbalancer',
            'vpostgresql', 'billing', 'subaccount'. The allowlist depends on the profile's zone;
            a rejected call lists the allowed services.
        action: Path under the service base, e.g. 'getServerInstanceList' or '/sub-accounts'.
        params (optional): Query parameters. Lists become name.1, name.2; dicts become name.key.
            Do not pass pageNo/page unless you want one specific page.
        fields (optional): Keep only these keys in each list item (dot paths allowed,
            e.g. ['serverName', 'serverInstanceStatus.code']).
        table (optional, default false): With fields, return the list as
            {"columns": [...], "rows": [[...], ...]}.
        paginate (optional, default true): Fetch every page when the first response is
            incomplete.
        profile (optional): Overrides the top-level profile for this item.

    profile, zone and host shared by all results are given once at the top. A list is
    incomplete when the result has 'truncated' or 'paging.complete' false (null: unknown).

    Args:
        calls: The calls to run, e.g.
            [{"service": "vserver", "action": "getServerInstanceList", "params": {"regionCode": "KR"}}].
        profile: Credential profile for every call. Required when more than one profile exists,
            unless each item names its own.
    """
    if not isinstance(calls, list) or not calls:
        return {"error": "calls must be a non-empty list"}
    if len(calls) > MAX_CALLS:
        return {"error": f"at most {MAX_CALLS} calls per request"}

    # All calls share one result budget, split evenly; a single call gets all of it.
    item_chars = max(MIN_ITEM_CHARS, MAX_RESULT_CHARS // len(calls))
    allowed_keys = {"service", "action", "params", "fields", "profile", "paginate", "table"}
    # Read the config once so every call in the request sees the same profiles.
    try:
        res = load_profiles()
    except Exception as exc:  # noqa: BLE001 - keep the MCP server alive
        return _unexpected(exc)

    async def one(http: httpx.AsyncClient, idx: int, item: Any) -> dict[str, Any]:
        try:
            if not isinstance(item, dict) or "service" not in item or "action" not in item:
                raise CallError("each call needs 'service' and 'action'")
            unknown = set(item) - allowed_keys
            if unknown:
                raise CallError(f"unknown keys {sorted(unknown)} (ncp_read is read-only; no method/body)")
            # A null item profile means "not given"; any other value must be a profile name.
            item_profile = item["profile"] if item.get("profile") is not None else profile
            _check_profile(item_profile)
            paginate = item.get("paginate", True)
            if not isinstance(paginate, bool):
                raise CallError("paginate must be true or false (JSON boolean, not a string)")
            p = _pick(item_profile, res)
            # In-flight requests are limited in client._send (NCP_MCP_CONCURRENCY).
            r = await call(
                http, p, item["service"], item["action"], method="GET",
                params=item.get("params"), body=None, paginate=paginate,
                fields=item.get("fields"), mode="read",
                max_chars=item_chars, table=item.get("table", False),
            )
        except CallError as exc:
            r = {"error": str(exc)}
        except Exception as exc:  # noqa: BLE001 - one bad item must not fail the others
            r = _unexpected(exc)
        return {"index": idx, **r}

    try:
        async with _reads() as http:
            results = await asyncio.gather(*(one(http, i, c) for i, c in enumerate(calls)))
    except CallError as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - keep the MCP server alive
        return _unexpected(exc)
    failed = sum(1 for r in results if "error" in r)
    out: dict[str, Any] = {"count": len(results), "failed": failed}
    # A value every result that carries it shares is given once, at the top. Results without
    # it (rejected before sending) never used one. Differing values stay on each result.
    for key in ("profile", "zone", "host"):
        values = {r[key] for r in results if key in r}
        if len(values) == 1:
            out[key] = values.pop()
            for r in results:
                r.pop(key, None)
    out["results"] = list(results)
    return out


async def ncp_write(
    service: str,
    action: str,
    method: str = "GET",
    params: dict[str, Any] | None = None,
    body: Any = None,
    profile: ProfileName | None = None,
) -> dict[str, Any]:
    """Call one Ncloud API that creates, changes or deletes resources.

    Only registered when the server runs with NCP_ALLOW_WRITE=true, and each call must
    match an NCP_WRITE_ALLOWLIST entry: 'service:action' for GET, or
    'METHOD service:action' for other methods. Read-only actions are
    rejected here; use ncp_read for those. Writes are never retried: on a timeout the
    outcome is unknown, so check the resource state before trying again.

    Args:
        service: Ncloud service key (see ncp_read).
        action: e.g. 'stopServerInstances', 'deletePublicIpInstance', or a REST path.
        method: HTTP method. Shared-gateway actions take GET or POST (same call);
            REST services use POST/PUT/PATCH/DELETE as documented per API.
        params: Query parameters (lists become name.1, name.2).
        body: JSON body for REST-style services.
        profile: Credential profile. Required when more than one profile exists.
    """
    return await _write(profile, service, action, method, params, body)


if guard.write_allowed():
    _tool(WRITE)(ncp_write)


def main() -> None:
    # httpx logs every request URL at INFO; keep stderr quiet.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    mcp.run()


if __name__ == "__main__":
    main()
