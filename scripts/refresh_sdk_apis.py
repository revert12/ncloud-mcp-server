"""Rebuild tests/data/ncp_sdk_apis.txt: SDK APIs that the API guides do not document.

    uv run python scripts/refresh_sdk_apis.py            # clone the latest SDK (needs git)
    uv run python scripts/refresh_sdk_apis.py --sdk DIR  # use a local ncloud-sdk-go-v2 checkout

The guard tests check every connected API guide operation (src/ncp_mcp/data/ncp_docs.json).
The official Go SDK (github.com/NaverCloudPlatform/ncloud-sdk-go-v2) lists some APIs the
guides do not: services without guide pages (clouddb, vses at /api/v1), and actions only the
SDK has or names differently. Only those rows are kept here, so the guide stays the main
source and the SDK fills its gaps. Refresh after refreshing the docs spec.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from make_docs_spec import write_atomic

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "data" / "ncp_sdk_apis.txt"
SPEC = ROOT / "src" / "ncp_mcp" / "data" / "ncp_docs.json"
SDK_URL = "https://github.com/NaverCloudPlatform/ncloud-sdk-go-v2"
_ROW_RE = re.compile(r"\| \*\*(Get|Post|Put|Patch|Delete)\*\* ([^ |]+)")  # | **Post** /getServerInstanceList |


def path_key(path: str) -> str:
    """Path with placeholder names dropped: guide and SDK name them differently."""
    return re.sub(r"\{[^}]*\}", "{}", path).rstrip("/") or "/"


def sdk_rows(sdk: Path) -> list[tuple[str, str, str]]:
    rows = set()
    for readme in sorted((sdk / "services").glob("*/README.md")):
        for method, path in _ROW_RE.findall(readme.read_text(encoding="utf-8")):
            rows.add((readme.parent.name, method, path))
    return sorted(rows)


def guide_keys(spec: Path) -> set[tuple[str, str]]:
    docs = json.loads(spec.read_text(encoding="utf-8"))["docs"]
    # The SDK covers the public zone only.
    return {(d["service"], path_key(d["action"])) for d in docs if d["zone"] == "pub"}


def write(rows: list[tuple[str, str, str]], rev: str, total: int) -> None:
    lines = [
        "# APIs in the official NCP Go SDK (github.com/NaverCloudPlatform/ncloud-sdk-go-v2)",
        f"# that the public-zone API guides do not document. SDK commit {rev}: {total} APIs,",
        f"# {len(rows)} kept. Columns: service, HTTP method used by the SDK, path.",
        "# Refresh: uv run python scripts/refresh_sdk_apis.py (see CONTRIBUTING.md).",
    ]
    lines += [" ".join(r) for r in rows]
    write_atomic(OUT, ("\n".join(lines) + "\n").encode("utf-8"))  # never a half-written list


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sdk", type=Path, help="local ncloud-sdk-go-v2 checkout (default: clone)")
    args = ap.parse_args(argv)

    with tempfile.TemporaryDirectory() as tmp:
        sdk = args.sdk
        if sdk is None:
            sdk = Path(tmp) / "sdk"
            subprocess.run(["git", "clone", "-q", "--depth", "1", SDK_URL, str(sdk)], check=True)
        rev = subprocess.run(["git", "-C", str(sdk), "log", "-1", "--format=%h (%cs)"],
                             check=True, capture_output=True, text=True).stdout.strip()
        rows = sdk_rows(sdk)

    covered = guide_keys(SPEC)
    kept = [r for r in rows if (r[0], path_key(r[2])) not in covered]
    write(kept, rev, len(rows))
    print(f"SDK {rev}: {len(rows)} APIs, {len(rows) - len(kept)} in the guides, "
          f"{len(kept)} written to {OUT.relative_to(ROOT)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
