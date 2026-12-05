"""Search and show the packaged API docs spec (data/ncp_docs.json).

The spec holds facts only: method, action and parameter names / types / required /
allowed values / defaults of every guide operation the allowlisted services can call.
Nothing here touches the network. Each result links to the guide page for the description.
Public: search, get, and hint (the doc pointer client.py adds to 400/404 results).
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import endpoints, guard

SPEC = Path(__file__).parent / "data" / "ncp_docs.json"
GUIDE_HOST = {
    "pub": "api.ncloud-docs.com",
    "gov": "api-gov.ncloud-docs.com",
    "fin": "api-fin.ncloud-docs.com",
}
MAX_RESULTS = 10
MAX_QUERY_CHARS = 200  # longer queries are refused: scoring cost grows with the word count
_CHUNK_RE = re.compile(r"[A-Za-z0-9]+|[가-힣]+")
_SPLIT_RE = re.compile(r"[A-Z]?[a-z]+|[0-9]+|[A-Z]+(?![a-z])|[가-힣]+")
_PLACEHOLDER_RE = re.compile(r"\{[^}]*\}")

# Korean -> English words, so Korean queries reach English action names (and English queries
# reach Korean titles). '|' separates alternatives; a multi-word value must match every word.
_KO = {
    "서버": "server", "인스턴스": "instance", "목록": "list", "리스트": "list", "조회": "get|list",
    "생성": "create", "추가": "add|create", "삭제": "delete", "제거": "delete|remove",
    "반납": "delete|return", "정지": "stop", "중지": "stop", "시작": "start",
    "재시작": "reboot|restart", "재부팅": "reboot", "변경": "change|update|set",
    "수정": "update|change|modify|set", "설정": "set|config", "재설정": "reset",
    "초기화": "reset|init", "로드밸런서": "load balancer", "로드": "load", "밸런서": "balancer",
    "리스너": "listener", "타겟": "target", "대상": "target", "그룹": "group",
    "네트워크": "network", "인터페이스": "interface", "서브넷": "subnet", "스냅샷": "snapshot",
    "볼륨": "volume", "스토리지": "storage", "블록": "block", "디스크": "disk", "크기": "size",
    "용량": "size", "공인": "public", "사설": "private", "아이피": "ip", "접근": "access",
    "제어": "control", "액세스": "access", "보안": "security", "규칙": "rule",
    "비용": "cost|demand", "요금": "cost|demand|charge", "청구": "demand", "사용량": "usage",
    "계약": "contract", "서브": "sub", "계정": "account", "역할": "role", "정책": "policy",
    "사용자": "user", "비밀번호": "password", "패스워드": "password", "루트": "root",
    "로그인": "login", "키": "key", "접속키": "access key", "인증서": "certificate",
    "클러스터": "cluster", "노드": "node", "풀": "pool", "백업": "backup", "복원": "restore",
    "캐시": "cache", "레디스": "redis", "쿠버네티스": "kubernetes|nks", "이미지": "image",
    "스펙": "spec", "상품": "product", "타입": "type", "존": "zone", "리전": "region",
    "지역": "region", "태그": "tag", "오토스케일링": "auto scaling", "스케일링": "scaling",
    "데이터베이스": "database|db", "상태": "status", "이력": "history", "버전": "version",
    "업그레이드": "upgrade", "파이프라인": "pipeline", "프로젝트": "project", "빌드": "build",
    "배포": "deploy", "커밋": "commit", "리포지토리": "repository", "저장소": "repository",
    "브랜치": "branch", "도메인": "domain", "검색": "search", "엔진": "engine",
    "연결": "associate|attach|connect", "할당": "associate|assign|allocate",
    "해제": "disassociate|detach|release|remove", "분리": "detach|disassociate",
    "라우트": "route", "라우팅": "route", "테이블": "table", "게이트웨이": "gateway",
    "피어링": "peering", "엔드포인트": "endpoint", "모니터링": "monitoring",
    "활성화": "enable", "비활성화": "disable", "로그": "log",
}
# English shorthands -> the words used in action names.
_EN = {
    "acg": "acg|access control group", "lb": "load balancer", "k8s": "kubernetes|nks",
    "kubernetes": "kubernetes|nks", "valkey": "valkey|cache", "nic": "network interface",
    "db": "db|database", "routing": "route|routing",
}
# Words a service key stands for (vloadbalancer -> load balancer); 'v' + name is handled below.
_SERVICE_WORDS = {
    "subaccount": "sub account", "loadbalancer": "load balancer", "autoscaling": "auto scaling",
    "vloadbalancer": "load balancer", "vautoscaling": "auto scaling",
    "vnks": "nks kubernetes", "vses": "search engine", "vses2": "search engine",
    "vcdss": "cloud data streaming kafka", "clouddb": "cloud db", "sourcecommit": "source commit",
    "sourcebuild": "source build", "sourcepipeline": "source pipeline",
    "vsourcedeploy": "source deploy", "vsourcepipeline": "source pipeline",
    "vmysql": "mysql db", "vpostgresql": "postgresql db", "vmongodb": "mongodb db",
    "vmssql": "mssql db",
}
# Action words that say little about what an operation is about: a query need not name them
# (getServerInstanceList answers "server list"), so they do not count as unmatched words.
_GENERIC = frozenset({"get", "list", "instance", "cloud"})
# Classic services rank after their VPC counterpart when everything else is equal.
_CLASSIC = frozenset({"server", "loadbalancer", "autoscaling"})
_REQUIRED_KEYS = {"zone": str, "service": str, "action": str, "method": list, "slug": str,
                  "title": str}
_KO_PARTICLES = ("에서", "으로", "하는", "하기", "해줘", "을", "를", "은", "는", "이", "가",
                 "의", "에", "로", "와", "과", "도", "만", "해")
_KO_MAX = max(map(len, _KO))
_W_ACTION, _W_TITLE, _W_SERVICE = 30, 20, 20


class DocsError(ValueError):
    pass


def _unreadable(reason: str) -> DocsError:
    return DocsError(f"cannot read the packaged docs spec: {reason} (reinstall the package)")


@lru_cache(maxsize=1)
def _docs() -> tuple[dict[str, Any], ...]:
    """The spec rows, checked once: a damaged file raises DocsError saying what is wrong."""
    try:
        data = json.loads(SPEC.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise _unreadable("the file is missing") from None
    except UnicodeDecodeError:
        raise _unreadable("not UTF-8 text") from None
    except OSError as exc:
        raise _unreadable(f"{type(exc).__name__}") from None
    except ValueError as exc:  # json.JSONDecodeError
        raise _unreadable(f"not valid JSON ({exc})") from None
    rows = data.get("docs") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise _unreadable("no 'docs' list")
    for i, d in enumerate(rows):
        if not isinstance(d, dict):
            raise _unreadable(f"docs[{i}] is not an object")
        for key, kind in _REQUIRED_KEYS.items():
            if not isinstance(d.get(key), kind):
                raise _unreadable(f"docs[{i}] has no valid '{key}'")
        params = d.get("params")
        if params is not None and not (isinstance(params, list)
                                       and all(isinstance(x, dict) for x in params)):
            raise _unreadable(f"docs[{i}] has invalid 'params'")
    return tuple(rows)


def _words(text: str) -> list[str]:
    """Lowercase words; camelCase and paths are split (getServerInstanceList -> get server ...)."""
    return [w.lower() for w in _SPLIT_RE.findall(text)]


def _whole_words() -> frozenset[str]:
    """Words a query uses whole even though camelCase splitting would cut them (MySQL, k8s)."""
    services = {s for z in GUIDE_HOST for s in endpoints.allowed_services(z)}
    return frozenset(services | {s[1:] for s in services if s.startswith("v")} | set(_EN))


def _query_words(text: str) -> list[str]:
    """Like _words, but a run of letters/digits that is a known word as a whole stays one
    word: 'MySQL' -> mysql (not my, sql), 'k8s' -> k8s (not k, 8, s)."""
    whole = _whole_words()
    out: list[str] = []
    for chunk in _CHUNK_RE.findall(text):
        low = chunk.lower()
        out += [low] if low in whole else _words(chunk)
    return out


def _stem(w: str) -> str:
    """instances -> instance, policies -> policy (applied to both query and docs)."""
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us")):
        if w.endswith("ies"):
            return w[:-3] + "y"
        return w[:-2] if w.endswith("sses") else w[:-1]
    return w


def _is_ko(w: str) -> bool:
    return "가" <= w[0] <= "힣"


def _ko_split(chunk: str) -> list[str]:
    """'서버인스턴스목록을' -> 서버 인스턴스 목록: longest known terms, particles dropped."""
    parts: list[str] = []
    rest, i = "", 0
    while i < len(chunk):
        n = next((n for n in range(min(_KO_MAX, len(chunk) - i), 0, -1) if chunk[i:i + n] in _KO), 0)
        if not n:
            rest += chunk[i]
            i += 1
            continue
        parts += [rest, chunk[i:i + n]] if rest else [chunk[i:i + n]]
        rest, i = "", i + n
    if rest:
        parts.append(rest)
    out = []
    for w in parts:
        if w not in _KO:
            if w in _KO_PARTICLES:
                continue
            p = next((p for p in _KO_PARTICLES if w.endswith(p) and len(w) - len(p) >= 2), "")
            w = w[: len(w) - len(p)]
        out.append(w)
    return out


def _alts(text: str) -> tuple[tuple[str, ...], ...]:
    return tuple(tuple(_stem(w) for w in alt.split()) for alt in text.split("|"))


def _concepts(text: str) -> list[tuple[str, tuple[tuple[str, ...], ...]]]:
    """Each query word as (raw word, alternatives); an alternative is a tuple of stemmed words."""
    out = []
    for w in _query_words(text):
        if _is_ko(w):
            out += [(k, _alts(_KO[k]) if k in _KO else ()) for k in _ko_split(w)]
        else:
            alts = {(_stem(w),)} | set(_alts(_EN.get(w, "") or w)) | set(_alts(_SERVICE_WORDS.get(w, "") or w))
            out.append((w, tuple(sorted(alts))))
    # A word given twice is one concept.
    return list(dict.fromkeys(out))


@lru_cache(maxsize=8192)
def _index(service: str, action: str, title: str) -> tuple[frozenset[str], ...]:
    """(action words, title words + English for Korean title words, service words)."""
    act = frozenset(_stem(w) for w in _words(_PLACEHOLDER_RE.sub(" ", action)))
    ttl = {w for _raw, alts in _concepts(title) for alt in alts for w in alt}
    svc = {service, *_SERVICE_WORDS.get(service, "").split()}
    if service.startswith("v") and len(service) > 3:
        svc.add(service[1:])  # vserver -> server, vredis -> redis
    return act, frozenset(ttl), frozenset(_stem(w) for w in svc)


def _last_segment(action: str) -> str:
    segs = [s for s in action.split("/") if s and not s.startswith("{")]
    return segs[-1] if segs else ""


def _check_zone(zone: str | None) -> None:
    if zone is not None and zone not in GUIDE_HOST:
        raise DocsError(f"unknown zone '{zone}'. use one of {sorted(GUIDE_HOST)}")


def _score(d: dict[str, Any], query: str, concepts: list) -> tuple[int, int]:
    """(score, action words the query left unmatched). Action-name hits outweigh title hits.

    Unmatched words exclude _GENERIC ones and, when the query named the service, the
    service's own words (getCloudMysqlInstanceList for "MySQL list" leaves none)."""
    exact = query.lower()
    if exact in (_last_segment(d["action"]).lower(), d["title"].lower()):
        return 1000, 0  # the exact operation name
    act, ttl, svc = _index(d["service"], d["action"], d["title"])
    total = hits = 0
    used: set[str] = set()
    for raw, alts in concepts:
        best = _W_TITLE if _is_ko(raw) and raw in d["title"] else 0
        for alt in alts:
            words = set(alt)
            if words <= act:
                best = max(best, _W_ACTION)
                used |= words
            elif words <= ttl:
                best = max(best, _W_TITLE)
            if words <= svc:
                best = max(best, _W_SERVICE)
                total += 1  # tie-break toward the service that was named
                used |= svc
        if best:
            hits += 1
            total += best
    if not hits:
        return 0, 0
    return total + (50 if hits == len(concepts) else 0), len(act - used - _GENERIC)


def _undocumented(service: str, zone: str | None) -> list[str]:
    """Zones where the service is allowlisted but the guides have no operation pages for it."""
    zones = [zone] if zone else list(GUIDE_HOST)
    if any(d["service"] == service and d["zone"] in zones for d in _docs()):
        return []
    return [z for z in zones if service in endpoints.allowed_services(z)]


def _undocumented_msg(service: str, zones: list[str]) -> str:
    elsewhere = sorted({d["zone"] for d in _docs() if d["service"] == service} - set(zones))
    if elsewhere:  # gov 'server' (Classic) has pages only in the public guide
        return (
            f"service '{service}' is allowed ({', '.join(zones)}) but that zone's API guide does "
            f"not document it. The {', '.join(elsewhere)} guide does: retry with "
            f"zone='{elsewhere[0]}' (same API there is likely, not verified)."
        )
    return (
        f"service '{service}' is allowed ({', '.join(zones)}) but the NCP API guides do not "
        "document it, so there is no offline spec. Check the official Ncloud SDK "
        "(e.g. ncloud-sdk-go-v2) or the service guide for its actions and parameters."
    )


def search(query: str, zone: str | None = None, service: str | None = None) -> dict[str, Any]:
    """Best matches for a name or words, English or Korean. Same operation in several zones is one row."""
    if not isinstance(query, str) or not query.strip():
        raise DocsError("query must be a non-empty string")
    if len(query) > MAX_QUERY_CHARS:
        raise DocsError(f"query is too long ({len(query)} characters, at most {MAX_QUERY_CHARS}); "
                        "use a few words or the action name")
    _check_zone(zone)
    concepts = _concepts(query)
    if not concepts:
        raise DocsError("query has no searchable words")
    service = service.strip().lower() if isinstance(service, str) and service.strip() else None

    best: dict[tuple[str, str, tuple[str, ...]], dict[str, Any]] = {}
    for d in _docs():
        if (zone and d["zone"] != zone) or (service and d["service"] != service):
            continue
        s, extra = _score(d, query.strip(), concepts)
        if not s:
            continue
        key = (d["service"], d["action"], tuple(d["method"]))
        row = best.setdefault(key, {"score": s, "extra": extra, "zones": [], "doc": d})
        row["zones"].append(d["zone"])
    ranked = sorted(best.values(), key=lambda r: (
        -r["score"], r["extra"], len(r["doc"]["action"]), r["doc"]["service"] in _CLASSIC,
        r["doc"]["service"]))
    results = [
        {
            "service": r["doc"]["service"],
            "action": r["doc"]["action"],
            "method": "|".join(r["doc"]["method"]) or "?",
            "title": r["doc"]["title"],
            "zones": sorted(r["zones"]),
        }
        for r in ranked[:MAX_RESULTS]
    ]
    out: dict[str, Any] = {"count": len(results), "results": results}
    if len(ranked) > MAX_RESULTS:
        out["note"] = f"{len(ranked)} matches, showing {MAX_RESULTS}; narrow with service= or zone="
    elif service and not results and (zones := _undocumented(service, zone)):
        out["note"] = _undocumented_msg(service, zones)
    return out


def _tool_hint(d: dict[str, Any]) -> str:
    shared = endpoints.is_shared(d["zone"], d["service"])
    methods = d["method"] or ["GET"]
    if guard.is_sensitive(d["action"]):
        return "ncp_write only (returns credentials)"
    if all(guard.is_read_only(m, d["action"], shared) for m in methods):
        return "ncp_read"
    return "ncp_write" + ("" if shared else f" method={'|'.join(methods)}")


def _param_line(p: dict[str, Any]) -> str:
    mark = {"required": "*", "conditional": "?"}.get(p.get("required", ""), "")
    parts = [str(p.get("name") or "?") + mark, p.get("type") or "-"]
    if p.get("in") not in (None, "query", "param"):
        parts.append(f"@{p['in']}")
    if p.get("values"):
        parts.append("in [" + "|".join(p["values"]) + "]")
    if p.get("default") is not None:
        parts.append("=" + str(p["default"]))
    return " ".join(parts)


def _render(d: dict[str, Any]) -> str:
    _host, base = endpoints.resolve(d["zone"], d["service"])
    methods = "|".join(d["method"]) or "?"
    if not d["method"] and endpoints.is_shared(d["zone"], d["service"]):
        methods = "GET|POST (method not stated in the guide; the shared gateway takes both)"
    lines = [
        f"{d['title']}",
        f"{methods} {base}{d['action'] if d['action'].startswith('/') else '/' + d['action']}",
        f"call: {_tool_hint(d)} service={d['service']} action={d['action']}",
        "params (* required, ? conditional):",
    ]
    if d.get("params") is None:  # the guide's table mixes services (vcache/vredis) and was not split
        lines.append("(not separable for this service in the guide; see the guide page)")
    else:
        lines += [_param_line(p) for p in d["params"]] or ["(none)"]
    return "\n".join(lines)


def _segments(path: str) -> list[str]:
    return path.strip().strip("/").lower().split("/")


def _path_match(want: list[str], have: list[str]) -> int | None:
    """Segments matched literally (a '{x}' in both counts), or None. A template '{x}' segment
    also matches any concrete segment, so '/clusters/abc/kubeconfig' finds '/clusters/{uuid}/kubeconfig'."""
    if len(want) != len(have):
        return None
    exact = 0
    for w, h in zip(want, have):
        w_ph, h_ph = w.startswith("{"), h.startswith("{")
        if w == h or (w_ph and h_ph):
            exact += 1
        elif not h_ph or w_ph or not w:
            return None
    return exact


def get(service: str, action: str, zone: str | None = None) -> dict[str, Any]:
    """One operation's request parameters. Zones with identical text are shown once.

    A concrete path matches its placeholder template; a literal match wins over a placeholder one.
    """
    if not isinstance(service, str) or not isinstance(action, str) or not service or not action:
        raise DocsError("service and action are required")
    _check_zone(zone)
    service = service.strip().lower()
    want = _segments(action)
    scored = []
    for d in _docs():
        if d["service"] == service and (not zone or d["zone"] == zone):
            m = _path_match(want, _segments(d["action"]))
            if m is not None:
                scored.append((m, d))
    top = max((m for m, _d in scored), default=None)
    found = [d for m, d in scored if m == top]
    if not found:
        if zones := _undocumented(service, zone):
            raise DocsError(_undocumented_msg(service, zones))
        raise DocsError(
            f"no doc for service '{service}' action '{action}'. "
            "Use ncp_search_docs to find the exact service and action."
        )
    # Zones whose text is identical are shown once; each zone keeps its own guide page.
    groups: dict[str, dict[str, str]] = {}
    for d in found:
        pages = groups.setdefault(_render(d), {})
        pages[d["zone"]] = f"https://{GUIDE_HOST[d['zone']]}/docs/{d['slug']}"
    return {"docs": [{"zones": sorted(pages), "guide": pages, "text": text} for text, pages in groups.items()]}


def hint(zone: str, service: str, action: str) -> str | None:
    """For a 400/404 API answer: point to the documented operation, or to similar ones.

    Never raises: the API error it accompanies matters more, so any failure (a damaged spec
    included) gives None.
    """
    try:
        return _hint(zone, service, action)
    except Exception:  # noqa: BLE001
        return None


def _hint(zone: str, service: str, action: str) -> str | None:
    try:
        get(service, action, zone)
        return (f"the guide documents this action: ncp_get_doc service={service} "
                f"action={action} zone={zone} shows its required parameters")
    except DocsError:
        pass
    try:
        found = search(action[:MAX_QUERY_CHARS], zone, service)["results"][:3]
    except DocsError:
        return None
    if not found:
        zones = _undocumented(service, zone)
        return _undocumented_msg(service, zones) if zones else None
    names = ", ".join(f"{r['method']} {r['action']}" for r in found)
    return f"no guide operation '{action}' for {service} in {zone}. Similar: {names} (see ncp_get_doc)"
