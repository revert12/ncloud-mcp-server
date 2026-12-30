"""Service allowlist: service -> (host, base path) per zone.

Only services whose API URL is documented are listed. Sources:
  * the NCP API guides (api.ncloud-docs.com, api-gov..., api-fin...): host from each
    service's overview page, base path from its operation pages (docmap.py ties the pages
    to these keys)
  * clouddb (Classic) and vses (/api/v1): no guide pages; official ncloud-sdk-go-v2
    READMEs only. The guide documents Search Engine Service under /api/v2 (vses2).
  * gov server (Classic): no guide pages; a live call on the gov gateway (issue #12).
Calls to any other service are rejected. Extra shared-gateway services can be enabled
explicitly with NCP_MCP_EXTRA_SERVICES="gov:cdn,fin:cdn" (zone:service, mapped to
https://<zone gateway>/<service>/v2).
"""

from __future__ import annotations

import os
import re

from .guard import shown

ZONE_ROOT = {
    "pub": "ntruss.com",
    "gov": "gov-ntruss.com",
    "fin": "fin-ntruss.com",
}

GATEWAY = {
    "pub": "ncloud.apigw.ntruss.com",
    "gov": "ncloud.apigw.gov-ntruss.com",
    "fin": "fin-ncloud.apigw.fin-ntruss.com",
}

_SHARED_V2 = {
    "pub": (
        "autoscaling", "cdn", "clouddb", "loadbalancer", "server", "vautoscaling", "vhadoop",
        "vloadbalancer", "vmongodb", "vmssql", "vmysql", "vnas", "vpc", "vpostgresql",
        "vcache", "vredis", "vserver",
    ),
    # gov "server" (Classic): no gov guide pages; a signed GET of
    # /server/v2/getAccessControlGroupList on the gov gateway returned 200 (issue #12).
    "gov": (
        "server", "vserver", "vpc", "vloadbalancer", "vautoscaling", "vnas", "vmysql", "vpostgresql",
        "vredis", "vcache", "vmssql", "vmongodb",
    ),
    "fin": (
        "vserver", "vpc", "vloadbalancer", "vautoscaling", "vnas", "vmysql", "vpostgresql",
        "vredis", "vcache", "vmssql", "vmongodb",
    ),
}

# Services that are not on the shared gateway: full host + base path.
_SPECIAL: dict[str, dict[str, tuple[str, str]]] = {
    "pub": {
        "billing": ("billingapi.apigw.ntruss.com", "/billing/v1"),
        "subaccount": ("subaccount.apigw.ntruss.com", "/api/v1"),
        "sts": ("sts.apigw.ntruss.com", "/api/v1"),
        "vnks": ("nks.apigw.ntruss.com", "/vnks/v2"),
        "vses": ("vpcsearchengine.apigw.ntruss.com", "/api/v1"),
        "vses2": ("vpcsearchengine.apigw.ntruss.com", "/api/v2"),
        "vcdss": ("clouddatastreamingservice.apigw.ntruss.com", "/api/v1"),
        "sourcecommit": ("sourcecommit.apigw.ntruss.com", "/api/v1"),
        "sourcebuild": ("sourcebuild.apigw.ntruss.com", "/api/v1"),
        "sourcepipeline": ("sourcepipeline.apigw.ntruss.com", "/api/v1"),
        "vsourcedeploy": ("vpcsourcedeploy.apigw.ntruss.com", "/api/v1"),
        "vsourcepipeline": ("vpcsourcepipeline.apigw.ntruss.com", "/api/v1"),
    },
    "gov": {
        "billing": ("billingapi.apigw.gov-ntruss.com", "/billing/v1"),
        # The government zone runs Sub Account API v2 (different paths and paging).
        "subaccount": ("subaccount.apigw.gov-ntruss.com", "/api/v2"),
        # Legacy STS (/api/v1); the guide also has Standardized STS v2 (/api/v2), not listed.
        "sts": ("sts.apigw.gov-ntruss.com", "/api/v1"),
    },
    "fin": {
        "billing": ("billingapi.apigw-pub.fin-ntruss.com", "/billing/v1"),
        # The financial guide's STS overview names subaccount.apigw.fin-ntruss.com, but all four
        # STS operation pages use sts.apigw.fin-ntruss.com, as the public and government
        # overviews do (sts.apigw.<zone>); the overview is taken as a typo. Not checked by a
        # live call.
        "sts": ("sts.apigw.fin-ntruss.com", "/api/v1"),
    },
}

# Services whose responses default to XML unless responseFormatType=json is sent.
JSON_PARAM_SERVICES = frozenset({"billing"})

_SERVICE_RE = re.compile(r"^[a-z][a-z0-9]{1,40}\Z")


class NotAllowed(ValueError):
    pass


def _parse_extra(item: str) -> tuple[tuple[str, str] | None, str | None]:
    """((zone, service), None) for a usable 'zone:service' entry, else (None, the reason).

    Zone and service are read without case and surrounding spaces ('PUB : CDN' = 'pub:cdn'),
    as everywhere else: NCLOUD_ZONE and ncloud_zone are lowercased, and a call's service is
    lowercased before it is resolved. The shape itself is not guessed at: another separator
    (';'), quotes or '*' are reported instead of being read some other way.
    """
    if "*" in item:
        return None, "wildcards are not supported; list each zone:service"
    if any(q in item for q in "\"'"):
        return None, "remove the quotes around the entry"
    if ";" in item:
        return None, "separate entries with ',' (not ';')"
    z, sep, svc = item.partition(":")
    if not sep:
        return None, "no ':' between zone and service (e.g. 'gov:cdn')"
    z, svc = z.strip().lower(), svc.strip().lower()
    if z not in ZONE_ROOT:
        return None, f"unknown zone (expected one of {', '.join(ZONE_ROOT)})"
    if not _SERVICE_RE.match(svc):
        return None, ("the service is not a service key (lowercase letters and digits); "
                      "separate entries with ',' and do not quote them")
    return (z, svc), None


def _extra(zone: str) -> set[str]:
    out = set()
    for item in os.environ.get("NCP_MCP_EXTRA_SERVICES", "").split(","):
        if item.strip():
            parsed, _ = _parse_extra(item.strip())
            if parsed and parsed[0] == zone:
                out.add(parsed[1])
    return out


def extra_services_problems() -> list[dict[str, str]]:
    """NCP_MCP_EXTRA_SERVICES entries that were not recognized, verbatim, with the reason."""
    out = []
    for item in os.environ.get("NCP_MCP_EXTRA_SERVICES", "").split(","):
        entry = item.strip()
        if entry:
            parsed, why = _parse_extra(entry)
            if parsed is None:
                out.append({"setting": "NCP_MCP_EXTRA_SERVICES", "entry": shown(entry), "problem": why})
    return out


def allowed_services(zone: str) -> list[str]:
    return sorted(set(_SHARED_V2[zone]) | set(_SPECIAL[zone]) | _extra(zone))


def is_shared(zone: str, service: str) -> bool:
    return service not in _SPECIAL[zone]


def resolve(zone: str, service: str) -> tuple[str, str]:
    """Return (host, base_path) for an allowlisted service, else raise NotAllowed."""
    if zone not in ZONE_ROOT:
        raise NotAllowed(f"unknown zone '{zone}'")
    service = (service or "").strip().lower()
    if not _SERVICE_RE.match(service):
        raise NotAllowed(f"invalid service name '{service}'")
    if service in _SPECIAL[zone]:
        return _SPECIAL[zone][service]
    if service in _SHARED_V2[zone] or service in _extra(zone):
        return GATEWAY[zone], f"/{service}/v2"
    raise NotAllowed(
        f"service '{service}' is not in the {zone} allowlist. allowed: {allowed_services(zone)}"
    )


def host_allowed(zone: str, host: str) -> bool:
    return host.endswith("." + ZONE_ROOT[zone])
