"""Write audit log: one JSON line per ncp_write call, when NCP_MCP_AUDIT_LOG names a file.

A line says who called what and how it ended, never with which values:

  {"time": "2026-12-06T01:02:03.456Z", "profile": "mycompany-pub", "zone": "pub",
   "method": "GET", "target": "ncloud.apigw.ntruss.com/vserver/v2/stopServerInstances",
   "param_keys": ["regionCode", "serverInstanceNoList"], "body_keys": [],
   "status": 200, "request_id": "...", "result": "ok"}

Parameter and body values are never written: they can hold passwords or init scripts.
Only their top-level key names are. ``result`` is one of
  * ok       - HTTP status below 400
  * error    - HTTP status 400 or above, or a network error before the request was sent
  * unknown  - NCP may have applied it: a timeout or broken connection after sending, HTTP 502
               or 504 from the gateway, an internal error, or the call cancelled in flight
  * rejected - refused before sending (not in NCP_WRITE_ALLOWLIST, unknown profile, bad input)
Rejected calls are logged too: they show what the agent tried to change, and cost nothing.
``target`` is host/path once the request is built, else the 'service:action' that was asked
for (a rejected call, e.g. "vserver:stopServerInstances").

Writing the line must never change the write's result: a failure adds 'audit_warning' to the
result instead (the request has already been sent by then).
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_TARGET = 300


def path() -> Path | None:
    value = os.environ.get("NCP_MCP_AUDIT_LOG", "").strip()
    return Path(value).expanduser() if value else None


def _keys(value: Any) -> list[str]:
    """Top-level key names of a JSON object, or of the objects in a JSON array."""
    if isinstance(value, dict):
        return sorted(str(k) for k in value)
    if isinstance(value, list):
        return sorted({str(k) for item in value if isinstance(item, dict) for k in item})
    return []


def request_id(data: Any) -> str | None:
    """NCP's requestId, at the top of the body or one level down (shared gateway)."""
    if not isinstance(data, dict):
        return None
    for node in (data, *(v for v in data.values() if isinstance(v, dict))):
        rid = node.get("requestId")
        if isinstance(rid, str) and rid:
            return rid[:100]
    return None


def record(
    *, profile: str | None, zone: str | None, method: Any, target: str | None,
    params: Any, body: Any, status: int | None, request_id: str | None, result: str,
) -> str | None:
    """Append one line when the log is enabled. Returns a warning when it could not be written."""
    file = path()
    if file is None:
        return None
    now = datetime.now(timezone.utc)
    line = {
        "time": now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z",
        "profile": profile if isinstance(profile, str) else None,
        "zone": zone,
        "method": method.upper() if isinstance(method, str) else None,
        "target": target[:MAX_TARGET] if isinstance(target, str) else None,
        "param_keys": _keys(params),
        "body_keys": _keys(body),
        "status": status,
        "request_id": request_id,
        "result": result,
    }
    try:
        with open(file, "a", encoding="utf-8", newline="\n") as fh:  # LF on Windows too
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001 - the write itself already happened
        return f"audit log not written ({type(exc).__name__}); NCP_MCP_AUDIT_LOG={file}"
    return None
