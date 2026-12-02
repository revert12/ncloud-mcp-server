"""Make the packaged docs spec from a full API guide spec.

    uv run python scripts/make_docs_spec.py <full spec .json> [--out src/ncp_mcp/data/ncp_docs.json]

The full spec (every guide page, parsed) is built outside this repository. This keeps only
operations connected to an allowlisted service (src/ncp_mcp/docmap.py) and only facts:
method, action, parameter names / types / required / location / allowed values / defaults.
No description text. A report of what was kept and skipped goes to stderr.

"params" is a list (empty: the guide lists none), or null when the page documents several
services in separate tables that could not be told apart (docmap.split_params).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ncp_mcp import docmap

FORMAT = 1
PARAM_KEYS = ("name", "type", "required", "in", "values", "default")
DEFAULT_OUT = Path(__file__).resolve().parents[1] / "src" / "ncp_mcp" / "data" / "ncp_docs.json"


def connected(zone: str, docs: list[dict]) -> tuple[list[dict], list[str]]:
    out, skipped, used = [], [], set()
    for doc in docs:
        if doc.get("kind") != "operation" or not docmap.node_services(zone, doc["path"]):
            continue
        hits = []
        eps = [{**ep, "uri": docmap.URI_FIXES.get((zone, ep["uri"]), ep["uri"])} for ep in doc.get("endpoints", [])]
        fixed = [ep["uri"] for ep, old in zip(eps, doc.get("endpoints", [])) if ep["uri"] != old["uri"]]
        if fixed:
            print(f"  {zone} typo corrected on {doc['slug']}: {fixed}", file=sys.stderr)
        for svc, action in docmap.assign(zone, doc["path"], [ep["uri"] for ep in eps]):
            for ep in eps:  # the methods of the endpoint that gave this action
                if docmap.action_for(zone, svc, ep["uri"]) == action:
                    hits.append((svc, action, tuple(ep["method"])))
        if not hits:
            skipped.append(f"{doc['slug']} {doc['endpoints'][0]['uri']}")
            continue
        params = [{k: p[k] for k in PARAM_KEYS if k in p} for p in doc.get("params", [])]
        # A page shared by services lists each one's table; None: not attributable to a service.
        per_service = docmap.split_params(list(dict.fromkeys(s for s, _, _ in hits)), params)
        for svc, ps in per_service.items():
            if ps is None:
                print(f"  {zone} WARNING params not attributable, written as null: "
                      f"{svc} {doc['slug']}", file=sys.stderr)
        used.add(next(k for n in range(len(docmap.node_key(doc["path"])), 0, -1)
                      if (k := docmap.node_key(doc["path"])[:n]) in docmap.NODES[zone]))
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("full_spec", type=Path)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)

    full = json.loads(args.full_spec.read_text(encoding="utf-8"))
    sources, docs = {}, []
    for zone, data in full["zones"].items():
        if zone not in docmap.NODES:
            continue
        sources[zone] = {k: data[k] for k in ("version_slug", "checked_at")}
        kept, skipped = connected(zone, data["docs"])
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
    args.out.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(d, ensure_ascii=False, separators=(",", ":")) for d in docs]
    head = json.dumps({"format": FORMAT, "sources": sources}, ensure_ascii=False)
    # One operation per line, so a refresh diff reads as the API change log.
    text = head[:-1] + ', "docs": [\n' + ",\n".join(lines) + "\n]}\n"
    args.out.write_bytes(text.encode("utf-8"))
    print(f"wrote {args.out} ({len(docs)} operations, {len(text.encode()):,} bytes)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
