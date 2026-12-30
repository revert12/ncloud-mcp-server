"""Which API guide pages belong to which allowlisted service.

The NCP API guides (api.ncloud-docs.com, api-gov..., api-fin...) group operation pages in a
category tree. NODES maps a tree node (its path, segments stripped) to the service keys of
endpoints.py that the node's operations are called through. Only these pages go into the
packaged docs spec: an operation the tools cannot call is not listed.

A page's URI is turned into the action that ncp_read / ncp_write take (the path under the
service base): the guide writes it as a path under the base (/getRouteTableList), with the
base (/vpc/v2/getRouteTableList), as a full URL, or as {SERVER_API_URL}/action (Classic).
A URI on another host or under another service's base is not connected and is skipped.
"""

from __future__ import annotations

import re
from itertools import permutations

from . import endpoints

# zone -> tree node path -> service keys. Several keys: the same page documents each
# (SourcePipeline Classic/VPC), or the URI base picks one (fin Cloud DB for Cache).
NODES: dict[str, dict[tuple[str, ...], tuple[str, ...]]] = {
    "pub": {
        ("Compute", "Server"): ("server",),
        ("Compute", "Server (VPC)"): ("vserver",),
        ("Compute", "Auto Scaling"): ("autoscaling",),
        ("Compute", "Auto Scaling (VPC)"): ("vautoscaling",),
        ("Storage", "NAS"): ("server",),  # Classic NAS is part of the server API
        ("Storage", "NAS (VPC)"): ("vnas",),
        ("Networking", "VPC"): ("vpc",),
        ("Networking", "Load Balancer"): ("loadbalancer",),
        ("Networking", "Load Balancer (VPC)"): ("vloadbalancer",),
        ("Content Delivery", "Global CDN"): ("cdn",),
        ("Big Data & Analytics", "Cloud Hadoop (VPC)"): ("vhadoop",),
        ("Big Data & Analytics", "Cloud Data Streaming Service"): ("vcdss",),
        ("Big Data & Analytics", "Search Engine Service"): ("vses2",),
        ("Database", "Cloud DB for MSSQL (VPC)"): ("vmssql",),
        ("Database", "Cloud DB for MongoDB (VPC)"): ("vmongodb",),
        ("Database", "Cloud DB for MySQL (VPC)"): ("vmysql",),
        ("Database", "Cloud DB for PostgreSQL (VPC)"): ("vpostgresql",),
        # API v2 (/vcache/v2: Redis, Valkey) and API v1 (/vredis/v2: Redis only) on the same pages.
        ("Database", "Cloud DB for Cache (VPC)"): ("vcache", "vredis"),
        ("Containers", "Ncloud Kubernetes Service (VPC)"): ("vnks",),
        ("Developer Tools", "SourceCommit"): ("sourcecommit",),
        ("Developer Tools", "SourceBuild"): ("sourcebuild",),
        ("Developer Tools", "SourceDeploy"): ("vsourcedeploy",),
        ("Developer Tools", "SourcePipeline"): ("sourcepipeline", "vsourcepipeline"),
        ("Management & Governance", "Sub Account"): ("subaccount",),
        ("Management & Governance", "Secure Token Service"): ("sts",),
        ("Platform", "Cost and Usage"): ("billing",),
        ("Platform", "Discount"): ("billing",),
        ("Platform", "List Price"): ("billing",),
        ("Platform", "Region"): ("billing",),
    },
    "gov": {
        ("Compute", "Server (VPC)"): ("vserver",),
        ("Compute", "Auto Scaling (VPC)"): ("vautoscaling",),
        ("Storage", "NAS (VPC)"): ("vnas",),
        ("Networking", "VPC"): ("vpc",),
        ("Networking", "Load Balancer (VPC)"): ("vloadbalancer",),
        ("Database", "Cloud DB for Cache (VPC)"): ("vcache", "vredis"),
        ("Database", "Cloud DB for MSSQL (VPC)"): ("vmssql",),
        ("Database", "Cloud DB for MongoDB (VPC)"): ("vmongodb",),
        ("Database", "Cloud DB for MySQL (VPC)"): ("vmysql",),
        ("Database", "Cloud DB for PostgreSQL (VPC)"): ("vpostgresql",),
        ("Platform", "Cost and Usage"): ("billing",),
        ("Platform", "Discount"): ("billing",),
        ("Platform", "List Price"): ("billing",),
        ("Platform", "Region"): ("billing",),
        ("Management & Governance", "Secure Token Service"): ("sts",),
        # Sub Account v2 (/api/v2) is the "Standardized API" node; the Legacy node is v1.
        ("Standardized API", "Management & Governance", "Sub Account"): ("subaccount",),
    },
    "fin": {
        ("Compute", "Server"): ("vserver",),
        ("Compute", "Auto Scaling"): ("vautoscaling",),
        ("Networking", "VPC"): ("vpc",),
        ("Networking", "Load Balancer"): ("vloadbalancer",),
        ("Storage", "NAS"): ("vnas",),
        ("Database", "Cloud DB for Cache"): ("vcache", "vredis"),
        ("Database", "Cloud DB for MSSQL"): ("vmssql",),
        ("Database", "Cloud DB for MongoDB"): ("vmongodb",),
        ("Database", "Cloud DB for MySQL"): ("vmysql",),
        ("Database", "Cloud DB for PostgreSQL"): ("vpostgresql",),
        ("Platform", "Cost And Usage"): ("billing",),
        ("Management & Governance", "Secure Token Service"): ("sts",),
        ("Platform", "Discount"): ("billing",),
        ("Platform", "List Price"): ("billing",),
        ("Platform", "Region"): ("billing",),
    },
}

# Guide URIs that are typos, corrected before they are connected. Add an entry only with evidence
# (other pages, the SDK); the guide data itself stays as published.
#
# Government guide, Cloud DB for Cache: four pages list the API v1 (Redis) action under the v2
# base, e.g. "/vcache/v2/addCloudRedisUserList" with a matching curl example. Every other
# Redis-named action (21 per zone, all three zones) is under /vredis/v2, including these pages'
# siblings (gov getCloudRedisUserList) and the same actions in the public and financial guides
# (createCloudRedisManualBackup); the official SDK has addCloudRedisUserList under vredis.
# Not checked by a live call.
URI_FIXES: dict[tuple[str, str], str] = {
    ("gov", f"/vcache/v2/{a}CloudRedis{b}"): f"/vredis/v2/{a}CloudRedis{b}"
    for a, b in (("add", "UserList"), ("change", "UserList"),
                 ("create", "ManualBackup"), ("delete", "ManualBackup"))
}

_URL_RE = re.compile(r"^https?://([^/]+)(/.*)?$")
_VAR_RE = re.compile(r"^\$?\{[A-Z_]+\}")       # {SERVER_API_URL}/getServerInstanceList
# /vpc/v2/..., /api/v1/..., and other regions' bases: /api/sgn-v1/..., /vnks/jpn-v2
_BASE_RE = re.compile(r"^/[A-Za-z]+/(?:[a-z]+-)?v\d+(?=/|$)")


def node_key(path: list[str]) -> tuple[str, ...]:
    """Tree path as NODES keys it: segments stripped, a leading "Legacy API" dropped.

    The guides split each zone into "Legacy API" (the APIs these services call) and
    "Standardized API" (newer versions such as Sub Account v2). Older guide versions had
    no "Legacy API" level, so it is ignored; "Standardized API" nodes are listed with it.
    """
    parts = tuple(p.strip() for p in path)
    return parts[1:] if parts[:1] == ("Legacy API",) else parts


def node_for(zone: str, path: list[str]) -> tuple[str, ...] | None:
    """The deepest NODES key of the zone that is a prefix of a page's tree path, or None."""
    parts = node_key(path)
    for n in range(len(parts), 0, -1):
        if parts[:n] in NODES[zone]:
            return parts[:n]
    return None


def node_services(zone: str, path: list[str]) -> tuple[str, ...]:
    """Service keys of the deepest NODES entry that is a prefix of a page's tree path."""
    node = node_for(zone, path)
    return NODES[zone][node] if node is not None else ()


def fix_uri(zone: str, uri: str) -> str:
    """The guide URI with a known typo (URI_FIXES) corrected; otherwise unchanged.

    The URI is looked up without its query and surrounding whitespace.
    """
    return URI_FIXES.get((zone, uri.split("?", 1)[0].strip()), uri)


def action_for(zone: str, service: str, uri: str) -> str | None:
    """Path under the service base for a guide URI, or None if the URI is not this service's."""
    host, base = endpoints.resolve(zone, service)
    uri = uri.split("?", 1)[0].strip()
    m = _URL_RE.match(uri)
    if m:
        if m.group(1) != host:
            return None
        uri = m.group(2) or "/"
    else:
        uri = _VAR_RE.sub("", uri)
        if re.match(r"^[a-z]+[A-Z]\w*$", uri):
            uri = "/" + uri  # bare action name (getLoadBalancerListenerList)
    if not uri.startswith("/"):
        return None
    if uri == base or uri.startswith(base + "/"):
        uri = uri[len(base):]
    elif _BASE_RE.match(uri):
        return None  # /other/v2/...: another service's base
    return uri if uri not in ("", "/") else None


def _explicit(zone: str, service: str, uri: str) -> bool:
    """True if the URI names this service's base (or a full URL on its host), not just an action."""
    host, base = endpoints.resolve(zone, service)
    uri = uri.split("?", 1)[0].strip()
    m = _URL_RE.match(uri)
    if m:
        return m.group(1) == host
    return uri == base or uri.startswith(base + "/")


def assign(zone: str, path: list[str], uris: list[str] | str) -> list[tuple[str, str]]:
    """(service, action) pairs a guide operation is connected to.

    A page that serves two services lists each one's explicit path (Cloud DB for Cache:
    /vcache/v2/getCloudCacheX and /vredis/v2/getCloudRedisX) and sometimes also a bare
    action (/getCloudCacheX) for one of them. A service the page names explicitly does not
    take the page's bare actions: they belong to the other service. Pages that give only
    bare actions for several services (SourcePipeline Classic and VPC) go to each of them.
    """
    uris = [uris] if isinstance(uris, str) else uris
    uris = [fix_uri(zone, u) for u in uris]
    services = node_services(zone, path)
    named = {s for s in services if any(_explicit(zone, s, u) for u in uris)}
    out = []
    for svc in services:
        for uri in uris:
            if svc in named and not _explicit(zone, svc, uri):
                continue
            action = action_for(zone, svc, uri)
            if action is not None and (svc, action) not in out:
                out.append((svc, action))
    return out


# Services whose pages are shared with another service and whose parameter names tell the
# services apart. Cloud DB for Cache pages document API v2 (/vcache/v2, ...CloudCache...) and
# API v1 (/vredis/v2, ...CloudRedis...) with one parameter table each; the guide parser joins
# the tables into one list. A vcache parameter is never named Redis, a vredis one never Cache.
PARAM_NAME_EXCLUDES: dict[str, str] = {"vcache": "Redis", "vredis": "Cache"}


def param_blocks(params: list[dict]) -> list[list[dict]]:
    """Split a page's parameter list into its tables: a new table starts at the first repeated name.

    The name alone, not (name, in): the financial guide labels the same location "param" in one
    table and "query" in the other.
    """
    blocks: list[list[dict]] = [[]]
    for p in params:
        if any(q["name"] == p["name"] for q in blocks[-1]):
            blocks.append([])
        blocks[-1].append(p)
    return blocks


def split_params(services: list[str], params: list[dict]) -> dict[str, list[dict] | None]:
    """Each service's parameters of a page; None where the guide's tables cannot be attributed.

    A page of one service, or of services that names do not tell apart (SourcePipeline Classic
    and VPC share one table), gives every service the whole list. Otherwise the tables are
    matched to the services: an assignment is valid when no service gets a parameter named with
    its excluded word. A service gets a table only when every valid assignment gives it the
    same parameters (identical tables need no evidence); the order of tables is not used.
    """
    if not params or len(services) < 2 or not all(s in PARAM_NAME_EXCLUDES for s in services):
        return {s: params for s in services}
    blocks = param_blocks(params)
    if len(blocks) != len(services):
        return {s: None for s in services}

    def fits(svc: str, block: list[dict]) -> bool:
        return not any(PARAM_NAME_EXCLUDES[svc] in p["name"] for p in block)

    valid = [perm for perm in permutations(blocks)
             if all(fits(s, b) for s, b in zip(services, perm))]
    return {svc: valid[0][i] if valid and all(v[i] == valid[0][i] for v in valid) else None
            for i, svc in enumerate(services)}
