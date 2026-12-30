"""Make the packaged docs spec from a full API guide spec.

    uv run python scripts/make_docs_spec.py <full spec .json> [--out src/ncp_mcp/data/ncp_docs.json]

The full spec (every guide page, parsed) is built outside this repository. This keeps only
operations connected to an allowlisted service (src/ncp_mcp/docmap.py) and only facts:
method, action, parameter names / types / required / location / allowed values / defaults.
No description text. A report of what was kept and skipped goes to stderr.

"params" is a list (empty: the guide lists none), or null when the page documents several
services in separate tables that could not be told apart (docmap.split_params).

Checks (a refresh must not ship a broken spec):
  * the full spec's "format" must be INPUT_FORMAT, and every zone of docmap.NODES must be in
    it and keep at least one operation, and a zone must have the keys this script reads
    (version_slug, checked_at, docs; slug, title, path, endpoints of an operation); otherwise
    nothing is written and the exit code is 1;
  * an action that guard.valid_action rejects (placeholders replaced), that still carries a
    service base (/vloadbalancer/v2getX) or that repeats its first half (/a/b/a/b) is reported
    as a WARNING and left out (--keep-suspect keeps it);
  * a parameter without a name is reported and left out.
The output is written to a temporary file and then moved over --out.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ncp_mcp import docmap, guard

FORMAT = 1
INPUT_FORMAT = 1  # "format" of the full guide spec this script understands
_PLACEHOLDER_RE = re.compile(r"\{[^}]*\}")
_BASE_LEFT_RE = re.compile(r"^/[a-z]+/v\d")  # /vloadbalancer/v2getX: base not removed
PARAM_KEYS = ("name", "type", "required", "in", "values", "default")
DEFAULT_OUT = Path(__file__).resolve().parents[1] / "src" / "ncp_mcp" / "data" / "ncp_docs.json"


class SpecError(Exception):
    """The full spec cannot be turned into a packaged spec."""


def suspect(action: str) -> str | None:
    """Why an action looks wrong (a parsing or guide error), or None."""
    if not guard.valid_action(_PLACEHOLDER_RE.sub("x", action)):
        return "invalid action path"
    if _BASE_LEFT_RE.match(action):
        return "service base left in the action"
    segs = [s for s in action.split("/") if s]
    half = len(segs) // 2
    if half and len(segs) % 2 == 0 and segs[:half] == segs[half:]:
        return "path repeats its first half"
    return None


def _params(zone: str, doc: dict) -> list[dict]:
    out = []
    for p in doc.get("params", []):
        if not isinstance(p, dict) or not isinstance(p.get("name"), str) or not p["name"].strip():
            print(f"  {zone} WARNING parameter without a name left out: {doc['slug']} {p!r}",
                  file=sys.stderr)
            continue
        out.append({k: p[k] for k in PARAM_KEYS if k in p})
    return out


def connected(zone: str, docs: list[dict], keep_suspect: bool = False) -> tuple[list[dict], list[str]]:
    out, skipped, used = [], [], set()
    for doc in docs:
        if doc.get("kind") != "operation" or not docmap.node_services(zone, doc["path"]):
            continue
        hits = []
        eps = [{**ep, "uri": docmap.fix_uri(zone, ep["uri"])} for ep in doc.get("endpoints", [])]
        fixed = [ep["uri"] for ep, old in zip(eps, doc.get("endpoints", [])) if ep["uri"] != old["uri"]]
        if fixed:
            print(f"  {zone} typo corrected on {doc['slug']}: {fixed}", file=sys.stderr)
        left_out = False
        for svc, action in docmap.assign(zone, doc["path"], [ep["uri"] for ep in eps]):
            why = suspect(action)
            if why:
                left_out = not keep_suspect
                print(f"  {zone} WARNING {why}: {svc} {action} ({doc['slug']})"
                      + (", kept (--keep-suspect)" if keep_suspect else ", left out"), file=sys.stderr)
                if not keep_suspect:
                    continue
            for ep in eps:  # the methods of the endpoint that gave this action
                if docmap.action_for(zone, svc, ep["uri"]) == action:
                    hits.append((svc, action, tuple(ep["method"])))
        if not hits:
            if eps and not left_out:
                skipped.append(f"{doc['slug']} {eps[0]['uri']}")
            continue
        params = _params(zone, doc)
        # A page shared by services lists each one's table; None: not attributable to a service.
        per_service = docmap.split_params(list(dict.fromkeys(s for s, _, _ in hits)), params)
        for svc, ps in per_service.items():
            if ps is None:
                print(f"  {zone} WARNING params not attributable, written as null: "
                      f"{svc} {doc['slug']}", file=sys.stderr)
        used.add(docmap.node_for(zone, doc["path"]))
        names = {action.rsplit("/", 1)[-1] for _, action, _ in hits}
        for svc, action, methods in dict.fromkeys(hits):
            own = action.rsplit("/", 1)[-1]
            # A shared page is titled with one service's action name (addCloudCacheUserList);
            # the other service's operation gets its own name instead.
            title = own if doc["title"] in names - {own} else doc["title"]
            out.append({
                "zone": zone, "service": svc, "action": action, "method": list(methods),
                "slug": doc["slug"], "title": title, "params": per_service[svc],
            })
    for node in docmap.NODES[zone]:
        if node not in used:
            skipped.append(f"NODE WITH NO OPERATIONS: {'/'.join(node)} (guide tree changed?)")
    return out, skipped


def _check_zone(zone: str, data) -> None:
    """SpecError unless the zone has every key this script reads (FORMAT.md of the builder),
    instead of a KeyError or TypeError half way through."""
    if not isinstance(data, dict):
        raise SpecError(f"zone {zone}: not an object")
    for key in ("version_slug", "checked_at"):
        if not isinstance(data.get(key), str):
            raise SpecError(f"zone {zone}: {key} is {data.get(key)!r}, not a string")
    if not isinstance(data.get("docs"), list):
        raise SpecError(f"zone {zone}: docs is not a list")
    for i, doc in enumerate(data["docs"]):
        problem = _doc_problem(doc)
        if problem:
            raise SpecError(f"zone {zone}: docs[{i}] {problem}")


def _doc_problem(doc) -> str | None:
    """What an operation document lacks of the keys connected() reads; others need only be objects."""
    if not isinstance(doc, dict):
        return "is not an object"
    if doc.get("kind") != "operation":
        return None
    name = f"({doc.get('slug')!r})"
    for key, kind in (("slug", str), ("title", str), ("path", list)):
        if not isinstance(doc.get(key), kind):
            return f"{name} {key} is {doc.get(key)!r}"
    if not all(isinstance(p, str) for p in doc["path"]):
        return f"{name} path is not a list of strings"
    eps = doc.get("endpoints", [])
    if not isinstance(eps, list) or not all(
            isinstance(ep, dict) and isinstance(ep.get("uri"), str) and isinstance(ep.get("method"), list)
            for ep in eps):
        return f"{name} endpoints are not a list of {{method: [...], uri: ...}}"
    return None


def build(full: dict, keep_suspect: bool = False) -> tuple[list[dict], dict]:
    """(rows, sources) from a parsed full spec; SpecError when it cannot be used."""
    if not isinstance(full, dict) or full.get("format") != INPUT_FORMAT:
        got = full.get("format") if isinstance(full, dict) else None
        raise SpecError(f"full spec format is {got!r}, this script reads format {INPUT_FORMAT}")
    zones = full.get("zones")
    if not isinstance(zones, dict):
        raise SpecError("full spec has no 'zones' object")
    missing = sorted(set(docmap.NODES) - set(zones))
    if missing:
        raise SpecError(f"zones missing from the full spec: {missing}")
    sources, docs = {}, []
    for zone, data in zones.items():
        if zone not in docmap.NODES:
            continue
        _check_zone(zone, data)
        sources[zone] = {k: data[k] for k in ("version_slug", "checked_at")}
        kept, skipped = connected(zone, data["docs"], keep_suspect)
        if not kept:
            raise SpecError(f"zone {zone}: no operations connected (guide tree or parser changed?)")
        docs += kept
        per = Counter(d["service"] for d in kept)
        print(f"{zone}: {len(kept)} operations, {dict(sorted(per.items()))}", file=sys.stderr)
        for s in skipped:
            print(f"  {zone} skipped (not this service's URI): {s}", file=sys.stderr)
        keys = Counter((d["service"], tuple(d["method"]), d["action"]) for d in kept)
        for (svc, methods, action), n in keys.items():
            if n > 1:
                print(f"  {zone} {n} pages for {svc} {'|'.join(methods)} {action}", file=sys.stderr)

    docs.sort(key=lambda d: (d["zone"], d["service"], d["action"], d["slug"]))
    return docs, sources


def render(docs: list[dict], sources: dict) -> str:
    lines = [json.dumps(d, ensure_ascii=False, separators=(",", ":")) for d in docs]
    head = json.dumps({"format": FORMAT, "sources": sources}, ensure_ascii=False)
    # One operation per line, so a refresh diff reads as the API change log.
    return head[:-1] + ', "docs": [\n' + ",\n".join(lines) + "\n]}\n"


def write_atomic(path: Path, data: bytes) -> None:
    """Write to a temporary file beside ``path``, then replace it: never a half-written spec."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("full_spec", type=Path)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--keep-suspect", action="store_true",
                    help="keep actions that look wrong (still reported)")
    args = ap.parse_args(argv)

    try:
        full = json.loads(args.full_spec.read_text(encoding="utf-8"))
        docs, sources = build(full, args.keep_suspect)
    except (OSError, ValueError, SpecError) as exc:
        print(f"ERROR: {exc}; nothing written", file=sys.stderr)
        return 1
    text = render(docs, sources)
    write_atomic(args.out, text.encode("utf-8"))
    print(f"wrote {args.out} ({len(docs)} operations, {len(text.encode()):,} bytes)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
