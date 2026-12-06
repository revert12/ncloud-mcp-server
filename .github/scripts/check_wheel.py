"""Check a built wheel after installing it into a clean environment (used by CI).

Usage: python -I check_wheel.py <path to .whl>

Run it with the interpreter of an environment where only the wheel and its dependencies
are installed, and with -I so neither this directory nor the working directory is on
sys.path. Set NCP_MCP_CONFIG to a path that does not exist: the server then starts with
no profiles, so nothing here reads credentials or calls an NCP API.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import json
import os
import sys
import zipfile
from pathlib import Path

DATA = "ncp_mcp/data/ncp_docs.json"
# Tools a read-only server must offer; ncp_write appears only with NCP_ALLOW_WRITE=true.
REQUIRED_TOOLS = {"ncp_profiles", "ncp_read", "ncp_search_docs", "ncp_get_doc"}


def main(wheel: Path) -> None:
    config = os.environ.get("NCP_MCP_CONFIG", "")
    assert config and not Path(config).exists(), "set NCP_MCP_CONFIG to a missing path"
    assert os.environ.get("NCP_ALLOW_WRITE", "") == "", "unset NCP_ALLOW_WRITE"

    with zipfile.ZipFile(wheel) as zf:
        names = set(zf.namelist())
    assert DATA in names, f"{DATA} missing from {wheel.name}"

    import ncp_mcp
    from ncp_mcp import server

    where = Path(ncp_mcp.__file__).resolve().parent
    assert "site-packages" in where.parts, f"ncp_mcp imported from {where}, not the wheel"
    version = importlib.metadata.version("ncloud-mcp-server")
    assert ncp_mcp.__version__ == version, f"__version__ {ncp_mcp.__version__} != {version}"

    spec = json.loads((where / "data" / "ncp_docs.json").read_text(encoding="utf-8"))
    assert spec, "packaged ncp_docs.json is empty"

    tools = {t.name for t in asyncio.run(server.mcp.list_tools())}
    missing = REQUIRED_TOOLS - tools
    assert not missing, f"tools missing: {sorted(missing)}"
    assert "ncp_write" not in tools, "ncp_write registered without NCP_ALLOW_WRITE"
    assert server.PROFILE_NAMES == (), f"profiles loaded: {server.PROFILE_NAMES}"

    print(f"ok: ncloud-mcp-server {version} from {where}")
    print(f"tools: {sorted(tools)}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
