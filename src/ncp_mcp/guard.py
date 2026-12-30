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
    A segment that is not camelCase is also a write when, lowercased and without '-', '_'
    and '.', it starts with a verb of WRITE_VERBS (restartkafkaservice, RestartKafkaService,
    _restartKafkaService, restart-kafka-service). If the gateway matched paths without regard
    to case, such a variant would otherwise run the state change through ncp_read.
    WRITE_VERBS holds only the verbs that NCP actions really start with (API guides and SDK),
    not every English verb, so ordinary nouns are not caught: 'status' and 'stats' start with
    no such verb. Nouns that do start with one ('addons' = add + ons) are listed in
    NOUN_SEGMENTS, in the same lowercase form, as are camelCase nouns that only look like
    verbs (timeZone). tests/test_guard_apis.py checks that WRITE_VERBS covers every non-read
    verb in the data and that no documented read is blocked.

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
from collections.abc import Callable

READ_VERBS = frozenset({"get", "list", "describe", "check", "search", "view", "find"})

# Actions that are reads but return secrets (compared lowercase, per path segment).
SENSITIVE = frozenset({
    "getrootpassword",                    # server / vserver: root/admin password
    "getrootpasswordserverinstancelist",  # vserver: root passwords of many servers
    "kubeconfig",                         # vnks: GET /clusters/{uuid}/kubeconfig
})

# First words of the state-changing actions in the API guides and the SDK list (camelCase
# actions whose first word is not a read verb). Used to catch REST segments that spell such an
# action in another case. Left out on purpose: 'config' (configGroup) and 'time' (timeZone),
# which are nouns. tests/test_guard_apis.py fails when the data gains a verb missing here.
WRITE_VERBS = frozenset({
    "accept", "add", "assign", "associate", "attach", "backup", "change", "create", "delete",
    "detach", "disable", "disassociate", "download", "enable", "execute", "export", "flush",
    "import", "interrupt", "put", "reboot", "recreate", "release", "remove", "replace",
    "request", "reset", "restart", "restore", "resume", "rolling", "save", "set", "start",
    "stop", "suspend", "terminate", "test", "unassign", "update", "upgrade", "upload",
})

# REST path segments that start with a verb but are nouns, lowercase without '-', '_', '.'.
NOUN_SEGMENTS = frozenset({
    "timezone",      # sourcepipeline / vsourcepipeline: GET /timeZone (SDK), /trigger/timezone (guide)
    "addons",        # vnks: GET /clusters/{uuid}/addons (guide)
    "addonconfigs",  # vnks: GET /clusters/{uuid}/addon-configs (guide)
    "import",        # vses / vses2: GET /import/getDataImportHistory/{id} (guide, SDK)
})

_VERB_RE = re.compile(r"^([a-z]+)[A-Z]")
_SHARED_ACTION_RE = re.compile(r"^([a-z]+)[A-Z][A-Za-z0-9]*\Z")
# Path under a service base: letters, digits, '-', '_', '.', '/' and '{}' placeholders resolved by caller.
_ACTION_RE = re.compile(r"/?[A-Za-z0-9_\-./]{1,200}")


def valid_action(action: str) -> bool:
    """A path under a service base. fullmatch: '$' would also accept a trailing newline.

    A segment that is only dots or ends with a dot is refused: httpx removes '.' segments
    (so the signed path and the sent path would differ), and 'kubeconfig.' is the same
    resource as 'kubeconfig' to a lenient server.
    """
    return bool(
        isinstance(action, str)
        and _ACTION_RE.fullmatch(action)
        and ".." not in action
        and "//" not in action
        and not any(seg.endswith(".") for seg in action.split("/"))
    )


def _segments(action: str) -> list[str]:
    return [s for s in action.split("?", 1)[0].split("/") if s]


def _effective_method(method: str, shared: bool) -> str:
    m = method.strip().upper()
    return "GET" if shared and m == "POST" else m


def _key(seg: str) -> str:
    """Lowercase, without '-', '_' and '.': 'Restart_Kafka-Service' -> 'restartkafkaservice'."""
    return re.sub(r"[-_.]", "", seg.lower())


def write_reason(method: str, action: str, shared: bool = False) -> str | None:
    """Why ``method action`` is not proven read-only, or None when it is a read.

    ``action`` is the path under the service base, e.g. 'getServerInstanceList'.
    """
    m_eff = _effective_method(method, shared)
    if m_eff != "GET":
        return f"method {m_eff} changes resources"
    segs = _segments(action)
    verbs = ", ".join(sorted(READ_VERBS))
    if shared:
        if len(segs) == 1:
            m = _SHARED_ACTION_RE.match(segs[0])
            if m and m.group(1) in READ_VERBS:
                return None
        return ("on shared-gateway services a read is a single camelCase name starting with a "
                f"read verb ({verbs}), e.g. 'getServerInstanceList'")
    for seg in segs:
        key = _key(seg)
        if key in NOUN_SEGMENTS:
            continue
        m = _VERB_RE.match(seg)
        if m:
            if m.group(1) not in READ_VERBS:
                return (f"path segment '{seg}' is camelCase starting with '{m.group(1)}', not a read "
                        f"verb. On REST-style services every camelCase segment must start with a "
                        f"read verb ({verbs}); a camelCase resource name (e.g. a repository called "
                        "'myRepo') is treated the same way")
            continue
        verb = max((v for v in WRITE_VERBS if key.startswith(v)), key=len, default=None)
        if verb:
            return (f"path segment '{seg}' starts with the verb '{verb}' (compared without case, "
                    "'-', '_' and '.'), the start of NCP actions that change resources")
    return None


def is_read_only(method: str, action: str, shared: bool = False) -> bool:
    """``action`` is the path under the service base, e.g. 'getServerInstanceList'."""
    return write_reason(method, action, shared) is None


def is_sensitive(action: str) -> bool:
    """True if any path segment names an action that returns credentials.

    Compared without case, '-' and '_', and per dot-separated part, so 'kubeconfig.yaml',
    'kube-config' and 'Kubeconfig.' match 'kubeconfig' too.
    """
    return any(_key(part) in SENSITIVE for seg in _segments(action) for part in seg.split("."))


def write_allowed() -> bool:
    return os.environ.get("NCP_ALLOW_WRITE", "").strip().lower() in ("1", "true", "yes")


METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
# A service key, matched with fullmatch. endpoints.py uses it too.
SERVICE_RE = re.compile(r"[a-z][a-z0-9]{1,40}")
MAX_SHOWN = 120  # a reported entry is cut to this many characters


def shown(raw: str) -> str:
    """A configuration entry as reported back: verbatim, cut when very long."""
    return raw if len(raw) <= MAX_SHOWN else raw[:MAX_SHOWN] + "…"


def split_entries(env_name: str) -> list[str]:
    """The non-empty entries of a comma-separated environment setting, stripped."""
    return [e for e in (raw.strip() for raw in os.environ.get(env_name, "").split(",")) if e]


def entry_shape_problem(entry: str, wildcard_hint: str) -> str | None:
    """Why ``entry`` is refused before it is parsed ('*', quotes, ';'), else None.

    ``wildcard_hint`` ends the wildcard message: 'action' -> '...; list each action'.
    """
    if "*" in entry:
        return f"wildcards are not supported; list each {wildcard_hint}"
    if any(q in entry for q in "\"'"):
        return "remove the quotes around the entry"
    if ";" in entry:
        return "separate entries with ',' (not ';')"
    return None


def entry_problems(
    env_name: str, parse: Callable[[str], tuple[object | None, str | None]]
) -> list[dict[str, str]]:
    """Entries of ``env_name`` that ``parse`` (entry -> (value, why)) refuses, with the reason."""
    out = []
    for entry in split_entries(env_name):
        value, why = parse(entry)
        if value is None:
            out.append({"setting": env_name, "entry": shown(entry), "problem": why})
    return out


def _parse_entry(entry: str) -> tuple[str | None, str | None]:
    """('METHOD service:/action', None) for a usable entry, else (None, why it is not)."""
    why = entry_shape_problem(entry, "action")
    if why:
        return None, why
    method, _, rest = entry.partition(" ")
    if not rest.strip():  # no method given
        method, rest = "GET", entry
    if method.upper() not in METHODS:
        return None, f"expected '[METHOD ]service:action' with METHOD one of {', '.join(METHODS)}"
    svc, sep, act = rest.strip().partition(":")
    if not sep:
        return None, "no ':' between service and action (e.g. 'vserver:stopServerInstances')"
    svc, act = svc.strip().lower(), act.strip()
    if not SERVICE_RE.fullmatch(svc):
        return None, "the service is not a service key (lowercase letters and digits)"
    if not act or not valid_action(act):
        return None, ("the action is not a path (letters, digits, '-', '_', '.', '/'); "
                      "separate entries with ',' and do not quote them")
    return write_key(method, svc, act), None


def write_allowlist() -> frozenset[str]:
    """Normalized entries: 'METHOD service:/action' (method defaults to GET).

    Entries that cannot be read are left out (they could never match a call anyway: the
    call's action passes valid_action and its method is one of METHODS) and reported by
    write_allowlist_problems.
    """
    keys = (_parse_entry(entry)[0] for entry in split_entries("NCP_WRITE_ALLOWLIST"))
    return frozenset(k for k in keys if k)


def write_allowlist_problems() -> list[dict[str, str]]:
    """NCP_WRITE_ALLOWLIST entries that were not recognized, verbatim, with the reason."""
    return entry_problems("NCP_WRITE_ALLOWLIST", _parse_entry)


def write_key(method: str, service: str, action: str) -> str:
    """Canonical allowlist form, e.g. 'POST subaccount:/sub-accounts'."""
    return f"{method.strip().upper()} {service.strip().lower()}:/{action.strip().lstrip('/')}"


def write_permitted(method: str, service: str, action: str, shared: bool = False) -> bool:
    allow = write_allowlist()
    if _effective_method(method, shared) == "GET" and shared:
        # GET and POST are the same call on the shared gateway: either entry form counts.
        return any(write_key(m, service, action) in allow for m in ("GET", "POST"))
    return write_key(method, service, action) in allow
