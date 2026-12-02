"""Read-only classification and write allowlist.

Shared-gateway Ncloud actions are verb-first camelCase names
(getServerInstanceList, terminateServerInstances, ...) and accept GET even for
destructive actions, so the HTTP method alone is not enough.

The shared gateway takes GET and POST alike for every action (the API docs list
"GET | POST", e.g. https://api.ncloud-docs.com/docs/en/compute-vserver-server-getserverinstancelist;
the official SDK uses POST), so there POST is treated exactly like GET.

Read-only rules (anything not proven read-only is treated as a write):
  * non-GET -> write (POST counts as GET on the shared gateway)
  * shared-gateway service (/<service>/v2/<action>): read only if the action is exactly
    one segment, verb-first camelCase, with the verb in READ_VERBS
    (getServerInstanceList). Lowercase, PascalCase or nested paths are writes, so a
    gateway that is lenient about case or trailing segments cannot be used to sneak a
    destructive action through the read-only tools.
  * other services (REST style, e.g. /sub-accounts/{id}, /cost/getDemandCostList):
    write if ANY segment is verb-first camelCase with a non-read verb, else read.
    Some of these services change state over GET (vcdss /cluster/restartKafkaService/{id},
    vses /import/stopDataImportJob/{id}), which is why every segment is checked.
    NOUN_SEGMENTS lists camelCase nouns that only look like verbs (timeZone).

tests/test_guard_apis.py checks these rules against every connected API guide operation
(data/ncp_docs.json, all zones) plus the official SDK APIs the guides do not document
(tests/data/ncp_sdk_apis.txt): each read passes and each state-changing GET is blocked.
CONTRIBUTING.md explains how to refresh both.

Sensitive actions (SENSITIVE) return credentials such as server root passwords or
kubeconfigs. They are refused by the read-only tools and, like writes, can only be
called through ncp_write with an explicit NCP_WRITE_ALLOWLIST entry.

Writes need BOTH:
  * NCP_ALLOW_WRITE=true
  * a matching entry in NCP_WRITE_ALLOWLIST (comma separated), "[METHOD ]service:action":
      vserver:stopServerInstances          -> GET and POST (shared gateway: same thing)
      POST subaccount:/sub-accounts        -> POST only
      DELETE subaccount:/sub-accounts/123  -> DELETE only
    An entry without a method means GET. On REST services methods are distinct, so
    allowing a path for POST never also allows DELETE on it.
"""

from __future__ import annotations

import os
import re

READ_VERBS = frozenset({"get", "list", "describe", "check", "search", "view", "find"})

# Actions that are reads but return secrets (compared lowercase, per path segment).
SENSITIVE = frozenset({
    "getrootpassword",                    # server / vserver: root/admin password
    "getrootpasswordserverinstancelist",  # vserver: root passwords of many servers
    "kubeconfig",                         # vnks: GET /clusters/{uuid}/kubeconfig
})

# REST path segments that look verb-first but are nouns.
NOUN_SEGMENTS = frozenset({
    "timeZone",  # sourcepipeline / vsourcepipeline: GET /timeZone (SDK; the guide has /trigger/timezone)
})

_VERB_RE = re.compile(r"^([a-z]+)[A-Z]")
_SHARED_ACTION_RE = re.compile(r"^([a-z]+)[A-Z][A-Za-z0-9]*$")
# Path under a service base: letters, digits, '-', '_', '.', '/' and '{}' placeholders resolved by caller.
_ACTION_RE = re.compile(r"^/?[A-Za-z0-9_\-./]{1,200}$")


def valid_action(action: str) -> bool:
    return bool(
        isinstance(action, str)
        and _ACTION_RE.match(action)
        and ".." not in action
        and "//" not in action
    )


def _segments(action: str) -> list[str]:
    return [s for s in action.split("?", 1)[0].split("/") if s]


def _effective_method(method: str, shared: bool) -> str:
    m = method.strip().upper()
    return "GET" if shared and m == "POST" else m


def is_read_only(method: str, action: str, shared: bool = False) -> bool:
    """``action`` is the path under the service base, e.g. 'getServerInstanceList'."""
    if _effective_method(method, shared) != "GET":
        return False
    segs = _segments(action)
    if shared:
        if len(segs) != 1:
            return False
        m = _SHARED_ACTION_RE.match(segs[0])
        return bool(m) and m.group(1) in READ_VERBS
    for seg in segs:
        if seg in NOUN_SEGMENTS:
            continue
        m = _VERB_RE.match(seg)
        if m and m.group(1) not in READ_VERBS:
            return False
    return True


def is_sensitive(action: str) -> bool:
    """True if any path segment names an action that returns credentials."""
    return any(seg.lower() in SENSITIVE for seg in _segments(action))


def write_allowed() -> bool:
    return os.environ.get("NCP_ALLOW_WRITE", "").strip().lower() in ("1", "true", "yes")


def write_allowlist() -> frozenset[str]:
    """Normalized entries: 'METHOD service:/action' (method defaults to GET)."""
    out = set()
    for raw in os.environ.get("NCP_WRITE_ALLOWLIST", "").split(","):
        entry = raw.strip()
        if not entry:
            continue
        method, _, rest = entry.partition(" ")
        if not rest:  # no method given
            method, rest = "GET", entry
        svc, sep, act = rest.strip().partition(":")
        if sep:
            out.add(write_key(method, svc, act))
    return frozenset(out)


def write_key(method: str, service: str, action: str) -> str:
    """Canonical allowlist form, e.g. 'POST subaccount:/sub-accounts'."""
    return f"{method.strip().upper()} {service.strip().lower()}:/{action.strip().lstrip('/')}"


def write_permitted(method: str, service: str, action: str, shared: bool = False) -> bool:
    allow = write_allowlist()
    if _effective_method(method, shared) == "GET" and shared:
        # GET and POST are the same call on the shared gateway: either entry form counts.
        return any(write_key(m, service, action) in allow for m in ("GET", "POST"))
    return write_key(method, service, action) in allow
