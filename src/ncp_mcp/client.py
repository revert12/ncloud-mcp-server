"""Signed HTTP calls: allowlist, read-only guard, retries, concurrency limit, paging.

Paging rules (verified against getServerInstanceList docs and live calls):
  * pageNo 0 and 1 both return the first page; pageSize is required with pageNo.
  * Without pageNo the API returns the whole list and totalRows is the full count.
  * With pageNo, totalRows is the number of items on THAT page, not the total.
So: call once without pageNo; if fewer items than totalRows came back, fetch again
page by page (pageNo=1..N, N from totalRows and the page size) and report whether the
result is complete. Those pages are requested together (at most NCP_MCP_CONCURRENCY at a
time, the process-wide limit) and merged in page order; the merge stops at a failed,
repeated or differently shaped page, and the result is marked incomplete. REST services
that answer {items, hasNext, page} (Sub Account v1, page is 0-based) are followed one page
at a time with page=1..N while hasNext is true: the number of pages is not known ahead.

List detection, `fields` projection and result size capping live in shape.py.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import traceback
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from . import docs, endpoints, guard
from .config import Profile
from .shape import (
    as_count,
    cap_result,
    find_list,
    find_page,
    find_rest_page,
    project,
    to_table,
)
from .signer import signed_headers


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(os.environ.get(name, default))))
    except ValueError:
        return default


TIMEOUT = httpx.Timeout(float(_env_int("NCP_MCP_TIMEOUT", 30, 5, 120)))
RETRIES = _env_int("NCP_MCP_RETRIES", 2, 0, 5)           # extra attempts for read-only calls
MAX_CONCURRENCY = _env_int("NCP_MCP_CONCURRENCY", 5, 1, 20)  # in-flight requests per process
MAX_PAGES = 50
MAX_PAGE_SIZE = 1000
MAX_ERROR_BODY = 2000
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
MAX_BACKOFF = 10.0
# Upper bound on one result, measured as characters of its JSON text (~4 chars per token).
MAX_RESULT_CHARS = _env_int("NCP_MCP_MAX_RESULT_CHARS", 100_000, 10_000, 2_000_000)

_sem: asyncio.Semaphore | None = None


def _semaphore() -> asyncio.Semaphore:
    global _sem
    if _sem is None:
        _sem = asyncio.Semaphore(MAX_CONCURRENCY)
    return _sem


_log = logging.getLogger("ncp_mcp")


def log_internal(exc: BaseException) -> None:
    """Log where an unexpected exception was raised: file, line and function of each frame.

    Never the exception message or source lines: they can hold request values.
    """
    frames = traceback.extract_tb(exc.__traceback__)[-6:]
    where = " > ".join(f"{os.path.basename(f.filename)}:{f.lineno}:{f.name}" for f in frames)
    _log.error("internal error (%s) at %s", type(exc).__name__, where or "?")


async def _sleep(seconds: float) -> None:  # patched in tests
    await asyncio.sleep(seconds)


class CallError(Exception):
    """Error safe to show to the model (never contains credentials)."""


class SendError(CallError):
    """A request that failed in transport (no HTTP response).

    ``maybe_applied`` is true when the request may have reached NCP and was not retried, so a
    write's outcome is unknown. ``target`` is 'host/path' (no query string).
    """

    def __init__(self, message: str, maybe_applied: bool, target: str) -> None:
        super().__init__(message)
        self.maybe_applied = maybe_applied
        self.target = target


# Transport errors raised before the request left this process: it cannot have reached NCP.
_NOT_SENT = (httpx.ConnectError, httpx.ProxyError, httpx.UnsupportedProtocol,
             httpx.LocalProtocolError)


def flatten_params(params: dict[str, Any] | None) -> list[tuple[str, str]]:
    """Ncloud query style: lists -> name.1, name.2; dicts -> name.key."""
    out: list[tuple[str, str]] = []

    def walk(prefix: str, value: Any) -> None:
        if value is None:
            return
        if isinstance(value, dict):
            for k, v in value.items():
                walk(f"{prefix}.{k}", v)
        elif isinstance(value, (list, tuple)):
            for i, v in enumerate(value, start=1):
                walk(f"{prefix}.{i}", v)
        elif isinstance(value, bool):
            out.append((prefix, "true" if value else "false"))
        elif isinstance(value, (str, int, float)):
            out.append((prefix, str(value)))
        else:
            raise CallError(f"parameter '{prefix}' has unsupported type {type(value).__name__}")

    for key, val in (params or {}).items():
        if not isinstance(key, str) or not key:
            raise CallError("parameter names must be non-empty strings")
        walk(key, val)
    return out


def _build_path(base: str, action: str) -> str:
    if not isinstance(action, str) or not action.strip():
        raise CallError("action is empty")
    action = action.strip()
    if "://" in action or action.startswith("//"):
        raise CallError("action must be a path, not a URL")
    if ".." in action:
        raise CallError("action must not contain '..'")
    if not guard.valid_action(action):
        raise CallError("action contains invalid characters")
    if not action.startswith("/"):
        action = "/" + action
    return base.rstrip("/") + action


def _retry_after(resp: httpx.Response | None, attempt: int) -> float:
    if resp is not None:
        ra = resp.headers.get("Retry-After", "").strip()
        # isdigit() is also true for digits such as '²' that float() rejects.
        if ra.isascii() and ra.isdigit():
            try:
                return min(float(ra), MAX_BACKOFF)
            except ValueError:
                pass
    return min(0.5 * (2 ** attempt) + random.uniform(0, 0.3), MAX_BACKOFF)


async def _send(
    http: httpx.AsyncClient,
    profile: Profile,
    host: str,
    method: str,
    path: str,
    query: list[tuple[str, str]],
    body: Any,
    retry: bool = False,
) -> tuple[int, Any, int, bool]:
    """Send one signed request. Returns (status, payload, attempts, cut).

    ``cut`` is true when the body was not JSON and was cut to MAX_ERROR_BODY characters.
    Transport failures raise SendError.
    """
    qs = urlencode(query, quote_via=quote, safe="")
    uri = path + ("?" + qs if qs else "")
    content = None
    if body is not None:
        content = json.dumps(body, ensure_ascii=False).encode("utf-8")
    attempts = 0
    max_attempts = 1 + (RETRIES if retry else 0)
    while True:
        attempts += 1
        # Re-sign every attempt: the signature embeds a timestamp valid for 5 minutes.
        headers = signed_headers(method, uri, profile.access_key, profile.secret_key)
        if content is not None:
            headers["Content-Type"] = "application/json"
        resp: httpx.Response | None = None
        try:
            async with _semaphore():
                resp = await http.request(
                    method, f"https://{host}{uri}", headers=headers, content=content
                )
        except httpx.TimeoutException:
            if attempts < max_attempts:
                await _sleep(_retry_after(None, attempts))
                continue
            if retry:
                raise SendError(f"timeout after {attempts} attempt(s)", False, host + path) from None
            raise SendError(
                "timeout: the request may or may not have been applied by NCP. "
                "Check the resource state before sending it again.", True, host + path
            ) from None
        except httpx.HTTPError as exc:
            if retry and attempts < max_attempts and isinstance(exc, httpx.TransportError):
                await _sleep(_retry_after(None, attempts))
                continue
            name = type(exc).__name__
            if not retry and not isinstance(exc, _NOT_SENT):
                # The connection broke after the request may have been sent (ReadError,
                # RemoteProtocolError, a body that cannot be decoded, ...): like a timeout,
                # the outcome is unknown.
                raise SendError(
                    f"network error ({name}) after the request was sent: it may or may not have "
                    "been applied by NCP. Check the resource state before sending it again.",
                    True, host + path,
                ) from None
            raise SendError(f"network error: {name}", False, host + path) from None

        if resp.status_code in RETRY_STATUS and attempts < max_attempts:
            await _sleep(_retry_after(resp, attempts))
            continue
        cut = False
        try:
            payload: Any = resp.json()
        except ValueError:
            text = resp.text
            payload, cut = text[:MAX_ERROR_BODY], len(text) > MAX_ERROR_BODY
        return resp.status_code, payload, attempts, cut


# Paging parameters and their lowest valid value (pageNo 0 = first page; page is 0-based).
PAGING_PARAMS = {"pageNo": 0, "pageSize": 1, "page": 0, "size": 1}


def _int_param(params: dict[str, Any], key: str, lowest: int = 1) -> int | None:
    """Read an integer paging parameter (>= lowest), or None if absent."""
    value = params.get(key)
    if value is None or value == "":
        return None
    error = CallError(f"parameter '{key}' must be an integer >= {lowest}, got {value!r}")
    if isinstance(value, bool) or isinstance(value, float) and not value.is_integer():
        raise error
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise error from None
    if n < lowest:
        raise error
    return n


def _check_inputs(params: Any, fields: Any, body: Any) -> None:
    if params is not None and not isinstance(params, dict):
        raise CallError("params must be an object (JSON dict)")
    if fields is not None and (
        not isinstance(fields, list) or not all(isinstance(f, str) and f for f in fields)
    ):
        raise CallError("fields must be a list of non-empty strings")
    if body is not None and not isinstance(body, (dict, list)):
        raise CallError("body must be a JSON object or array")


def _checked_args(
    mode: str, service: Any, method: Any, params: Any, fields: Any, body: Any,
    paginate: Any, table: Any,
) -> tuple[dict[str, Any], str]:
    """Check a call's arguments; returns (params without empty paging values, METHOD)."""
    if mode not in ("read", "write"):
        # Every guard below depends on the mode: an unknown one must not skip them.
        raise CallError(f"unknown mode {mode!r}")
    if not isinstance(service, str) or not isinstance(method, str):
        raise CallError("service and method must be strings")
    _check_inputs(params, fields, body)
    if not isinstance(paginate, bool):
        raise CallError("paginate must be true or false")
    if not isinstance(table, bool):
        raise CallError("table must be true or false (JSON boolean, not a string)")
    if table and not fields:
        raise CallError("table=true needs 'fields': they are the table's columns")
    params = dict(params or {})
    for key, lowest in PAGING_PARAMS.items():
        if key in params and _int_param(params, key, lowest) is None:
            del params[key]  # None or "": not given (an empty 'pageNo=' is not sent either)
    method = method.upper()
    if method not in guard.METHODS:
        raise CallError(f"unsupported method {method}")
    return params, method


def _target(profile: Profile, service: str, action: str) -> tuple[str, str, str, str, bool]:
    """(host, service key, path, path under the base, shared gateway) of an allowed service."""
    try:
        host, base = endpoints.resolve(profile.zone, service)
    except endpoints.NotAllowed as exc:
        raise CallError(str(exc)) from None
    if not endpoints.host_allowed(profile.zone, host):
        raise CallError(f"host {host} is outside the {profile.zone} API gateway")
    service = service.strip().lower()

    path = _build_path(base, action)
    rel = path[len(base.rstrip("/")):]
    shared = endpoints.is_shared(profile.zone, service)
    return host, service, path, rel, shared


def _guard(mode: str, method: str, path: str, rel: str, service: str, action: str,
           shared: bool) -> bool:
    """Refuse what the mode may not send; returns whether the request is read-only.

    Order: credential reads, then writes in read mode; in write mode, reads, then
    NCP_ALLOW_WRITE, then NCP_WRITE_ALLOWLIST.
    """
    why_write = guard.write_reason(method, rel, shared)
    read_only = why_write is None
    sensitive = guard.is_sensitive(rel)
    if mode == "read" and sensitive:
        raise CallError(
            f"blocked: {method} {path} returns credentials (password/kubeconfig) and is not "
            "available in ncp_read. If really needed, call it with ncp_write after "
            f"adding '{service}:{action.strip()}' to NCP_WRITE_ALLOWLIST."
        )
    if mode == "read" and not read_only:
        msg = (f"blocked: {method} {path} is classified as a write operation: {why_write}. "
               "ncp_read only accepts GET actions proven read-only. Writes go through ncp_write "
               "(available only when the server runs with NCP_ALLOW_WRITE=true).")
        if not shared and method == "GET":
            msg += (" If this GET really only reads (for example a resource with a camelCase "
                    f"name), call it with ncp_write after adding '{service}:{action.strip()}' "
                    "to NCP_WRITE_ALLOWLIST.")
        raise CallError(msg)
    if mode == "write":
        if read_only and not sensitive:
            raise CallError(f"{method} {path} is read-only; use ncp_read instead.")
        if not guard.write_allowed():
            raise CallError("writes are disabled (start the server with NCP_ALLOW_WRITE=true).")
        if not guard.write_permitted(method, service, action, shared):
            entry = guard.write_key(method, service, action)
            if method == "GET" or (shared and method == "POST"):
                entry = entry.split(" ", 1)[1]  # GET/POST on the shared gateway: no method needed
            unread = guard.write_allowlist_problems()
            raise CallError(
                f"blocked: '{entry}' is not in NCP_WRITE_ALLOWLIST. Each write action must be "
                "allowed explicitly, with its HTTP method unless it is GET "
                "(e.g. 'vserver:stopServerInstances', 'POST subaccount:/sub-accounts')."
                + (f" Note: {len(unread)} NCP_WRITE_ALLOWLIST "
                   f"entr{'y was' if len(unread) == 1 else 'ies were'} not recognized; see "
                   "config_warnings in ncp_profiles." if unread else "")
            )
    return read_only


def _result_head(profile: Profile, mode: str, method: str, host: str, path: str, status: int,
                 read_only: bool, attempts: int, cut: bool) -> dict[str, Any]:
    """The fields every result starts with, in their order."""
    result: dict[str, Any] = {"profile": profile.name, "zone": profile.zone}
    if mode == "write":
        # One result per write: keep the full URL in one string and the read/write class
        # (true for a credential read allowed through NCP_WRITE_ALLOWLIST).
        result["request"] = f"{method} https://{host}{path}"
        result["status"] = status
        result["read_only"] = read_only
    else:
        result["host"] = host
        result["request"] = f"{method} {path}"
        result["status"] = status
    if attempts > 1:
        result["attempts"] = attempts
    if cut:
        result["truncated"] = {"returned": None, "total": None,
                               "reason": f"the response is not JSON; only its first "
                                         f"{MAX_ERROR_BODY:,} characters are kept"}
    return result


def _error_result(result: dict[str, Any], data: Any, zone: str, service: str, rel: str,
                  limit: int) -> dict[str, Any]:
    """An HTTP error: the body as 'error', a docs hint on 400/404, capped."""
    result["error"] = data
    if result["status"] in (400, 404):
        hint = docs.hint(zone, service, rel)
        if hint:
            result["hint"] = hint
    cap_result(result, limit, field="error")
    return result


def _data_result(result: dict[str, Any], data: Any, paging: dict[str, Any] | None,
                 fields: list[str] | None, table: bool, limit: int) -> dict[str, Any]:
    """A success: paging info, fields/table applied to the list, capped."""
    if paging is not None:
        data = paging.pop("_data")
        result["paging"] = paging
        if paging["complete"] is False:
            result["truncated"] = {k: paging.get(k) for k in ("returned", "total", "reason")}

    rows: tuple[dict, str] | None = None
    if fields:
        found = find_list(data)
        if found:
            node, list_key = found
            if table:
                node[list_key] = to_table(node[list_key], fields)
                rows = (node[list_key], "rows")
            else:
                node[list_key] = project(node[list_key], fields)
        else:
            result["fields_note"] = (f"fields{' and table' if table else ''} ignored: the response "
                                     "has no single list to filter (data is returned whole)")
    result["data"] = data
    # Measured with 'paging' still in place, so trimming sees the fields it may set.
    cap_result(result, limit, rows)
    p = result.get("paging")
    if p and p["complete"] is True and not p["auto"]:
        del result["paging"]  # whole list in the first response: one page, nothing to report
    return result


async def call(
    http: httpx.AsyncClient,
    profile: Profile,
    service: str,
    action: str,
    method: str = "GET",
    params: dict[str, Any] | None = None,
    body: Any = None,
    paginate: bool = True,
    fields: list[str] | None = None,
    mode: str = "read",
    max_chars: int | None = None,
    table: bool = False,
) -> dict[str, Any]:
    """Run one signed call and shape its result.

    Read mode gives 'host' and 'request' as 'METHOD /path' (ncp_read lifts a host shared by
    all its results to the top); write mode keeps 'request' as the full URL and 'read_only'.
    'paging' is left out when the first response held the whole list (it says nothing then).
    Nothing is sent unless every check (arguments, service, mode guard) passed.
    """
    params, method = _checked_args(mode, service, method, params, fields, body, paginate, table)
    host, service, path, rel, shared = _target(profile, service, action)
    read_only = _guard(mode, method, path, rel, service, action, shared)

    if (shared or service in endpoints.JSON_PARAM_SERVICES) \
            and "responseFormatType" not in params:
        params["responseFormatType"] = "json"

    status, data, attempts, cut = await _send(
        http, profile, host, method, path, flatten_params(params), body, retry=read_only
    )
    limit = max_chars or MAX_RESULT_CHARS
    result = _result_head(profile, mode, method, host, path, status, read_only, attempts, cut)
    if status >= 400:
        return _error_result(result, data, profile.zone, service, rel, limit)
    paging = None
    if read_only:
        paging = await _paginate(http, profile, host, method, path, params, data, paginate)
    return _data_result(result, data, paging, fields, table, limit)


def _summary(body: Any, limit: int = 200) -> str:
    """A short text of an error body for a 'reason' (the API's own error, no request data)."""
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


async def _get_page(
    http: httpx.AsyncClient, profile: Profile, host: str, method: str, path: str,
    query: dict[str, Any],
) -> tuple[int, Any, str | None]:
    """One page request: (status, body, None), or (0, None, error) when it failed in transport."""
    try:
        st, more, _, _ = await _send(http, profile, host, method, path, flatten_params(query),
                                     None, retry=True)
    except CallError as exc:
        return 0, None, str(exc)
    except Exception as exc:  # noqa: BLE001 - keep what the other pages returned
        log_internal(exc)
        return 0, None, f"internal error ({type(exc).__name__})"
    return st, more, None


def _page_failure(page_no: int, st: int, more: Any, err: str | None) -> str | None:
    if err is not None:
        return f"page {page_no} failed: {err}"
    if st >= 400:
        return f"page {page_no} failed with HTTP {st}: {_summary(more)}"
    return None


def _total_problem(node: dict, key: str) -> str:
    return (f"{key} is not a count ({_summary(node.get(key), 40)}); "
            "completeness unknown")


def _info(data: Any, *, auto: bool, complete: bool | None, pages: int, returned: int,
          total: int | None, reason: str | None = None) -> dict[str, Any]:
    """Paging info with the data under '_data'; 'reason' is left out when there is none."""
    info = {"_data": data, "auto": auto, "complete": complete, "pages": pages,
            "returned": returned, "total": total}
    if reason is not None:
        info["reason"] = reason
    return info


async def _paginate(
    http: httpx.AsyncClient,
    profile: Profile,
    host: str,
    method: str,
    path: str,
    params: dict[str, Any],
    data: Any,
    paginate: bool,
) -> dict[str, Any] | None:
    """Return paging info (+ '_data' with merged items) or None when not a list response."""
    page = find_page(data)
    if page:
        return await _page_total_rows(http, profile, host, method, path, params, data,
                                      paginate, page)
    if find_rest_page(data):
        return await _page_rest(http, profile, host, method, path, params, data, paginate)
    return _page_other(data)


async def _page_total_rows(
    http: httpx.AsyncClient, profile: Profile, host: str, method: str, path: str,
    params: dict[str, Any], data: Any, paginate: bool, page: tuple[dict, str, int | None],
) -> dict[str, Any]:
    """Shared gateway: a list with totalRows, refetched page by page when it is incomplete."""
    node, list_key, total = page
    got = len(node[list_key])
    if _int_param(params, "pageNo", 0) is not None:
        return _info(data, auto=False, complete=False, pages=1, returned=got, total=None,
                     reason="pageNo was given: this is one page only and totalRows counts "
                            "only the items on this page")
    if total is None:
        return _info(data, auto=False, complete=None, pages=1, returned=got, total=None,
                     reason=_total_problem(node, "totalRows"))
    if got >= total:
        return _info(data, auto=False, complete=True, pages=1, returned=got, total=total)
    if not paginate:
        return _info(data, auto=False, complete=False, pages=1, returned=got, total=total,
                     reason="paginate=false")
    # Server returned fewer than totalRows: refetch consistently page by page. The page
    # count is known, so the pages are requested together; _send keeps the process-wide
    # limit on requests in flight and retries each page on 429/5xx/timeouts.
    size = max(1, min(_int_param(params, "pageSize") or got or 100, MAX_PAGE_SIZE))
    needed = -(-total // size)
    count = min(needed, MAX_PAGES)
    fetched = await asyncio.gather(*(
        _get_page(http, profile, host, method, path, dict(params, pageNo=n, pageSize=size))
        for n in range(1, count + 1)))
    items: list = []
    reason = None
    prev: list | None = None
    for page_no, (st, more, err) in enumerate(fetched, start=1):
        reason = _page_failure(page_no, st, more, err)
        if reason:
            break
        nxt = find_page(more)
        if nxt is None:
            reason = f"page {page_no} has no list with totalRows"
            break
        if nxt[1] != list_key:
            reason = f"page {page_no} returned '{nxt[1]}' instead of '{list_key}'"
            break
        chunk = nxt[0][nxt[1]]
        if chunk and chunk == prev:
            reason = (f"page {page_no} repeated page {page_no - 1} "
                      "(the API may have ignored pageNo)")
            break
        items.extend(chunk)
        prev = chunk
        if len(chunk) < size:
            break
    if reason is None and len(items) > total:
        reason = f"more items ({len(items)}) than totalRows ({total}) were returned"
    if reason is None and len(items) < total:
        reason = (f"stopped at the {MAX_PAGES}-page limit" if needed > MAX_PAGES
                  else "fewer items than totalRows were returned")
    node[list_key] = items
    node["totalRows"] = total
    return _info(data, auto=True, complete=reason is None, pages=count, returned=len(items),
                 total=total, reason=reason)


async def _page_rest(
    http: httpx.AsyncClient, profile: Profile, host: str, method: str, path: str,
    params: dict[str, Any], data: Any, paginate: bool,
) -> dict[str, Any]:
    """REST APIs with 'items' and 'hasNext': followed one page at a time."""
    items = list(data["items"])
    total = as_count(data.get("totalItems"))
    if _int_param(params, "page", 0) is not None:
        return _info(data, auto=False, complete=not data["hasNext"], pages=1,
                     returned=len(items), total=total,
                     reason="page was given: this is one page only" if data["hasNext"] else None)
    if not data["hasNext"]:
        return _info(data, auto=False, complete=True, pages=1, returned=len(items), total=total)
    if not paginate:
        return _info(data, auto=False, complete=False, pages=1, returned=len(items), total=total,
                     reason="paginate=false")
    # One page at a time: only hasNext says whether another page exists.
    size = min(_int_param(params, "size") or len(items) or 10, MAX_PAGE_SIZE)
    pages, reason, has_next = 1, None, True
    prev = items
    for page_no in range(1, MAX_PAGES):
        st, more, err = await _get_page(http, profile, host, method, path,
                                        dict(params, page=page_no, size=size))
        pages += 1
        reason = _page_failure(page_no, st, more, err)
        if reason:
            break
        if not find_rest_page(more):
            reason = f"page {page_no} has no 'items' list and 'hasNext' flag"
            break
        if more["items"] and more["items"] == prev:
            reason = (f"page {page_no} repeated page {page_no - 1} "
                      "(the API may have ignored page)")
            break
        items.extend(more["items"])
        prev = more["items"]
        has_next = more["hasNext"]
        if not has_next or not more["items"]:
            break
    else:
        reason = f"stopped at the {MAX_PAGES}-page limit"
    if reason is None and has_next:
        reason = "server still reports more pages"
    data = dict(data, items=items, hasNext=False if reason is None else data["hasNext"])
    return _info(data, auto=True, complete=reason is None, pages=pages, returned=len(items),
                 total=total, reason=reason)


def _page_other(data: Any) -> dict[str, Any] | None:
    """Other list shapes: an incomplete first page is reported, not followed."""
    # Other list shapes (government Sub Account v2: totalElements; sourcecommit:
    # {"result": {"total", "repository"}}; vnks: {"clusters"}) are not followed automatically.
    # An incomplete first page is reported, and a list without a total says completeness is unknown.
    found = find_list(data)
    if found:
        node, key = found
        got = len(node[key])
        total_key = next((k for k in ("totalElements", "totalCount", "totalItems", "total")
                          if as_count(node.get(k)) is not None), None)
        if total_key is None:
            if len(node) > 1:  # a detail object that holds a list, not a list response
                return None
            return _info(data, auto=False, complete=None, pages=1, returned=got, total=None,
                         reason="the response has no total or paging fields; "
                                "completeness unknown")
        total = as_count(node[total_key])
        reason = None
        if got < total:
            reason = (f"only the first page was returned ({total_key}={total}); "
                      "request further pages explicitly")
        return _info(data, auto=False, complete=got >= total, pages=1, returned=got,
                     total=total, reason=reason)
    return None
