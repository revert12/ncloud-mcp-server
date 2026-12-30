"""scripts/refresh_sdk_apis.py with a local SDK checkout (no network)."""

import importlib.util
import shutil
import subprocess
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "refresh_sdk_apis.py"
_SPEC = importlib.util.spec_from_file_location("refresh_sdk_apis", _PATH)
rsa = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(rsa)


def _sdk(root: Path) -> Path:
    sdk = root / "sdk"
    readme = sdk / "services" / "vserver" / "README.md"
    readme.parent.mkdir(parents=True)
    # One API the guides document, one they do not.
    readme.write_text("| **Post** /getServerInstanceList |\n| **Post** /noSuchGuideAction |\n", encoding="utf-8")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "-C", str(sdk)]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "sdk"]):
        subprocess.run([*git, *args], check=True, capture_output=True)
    return sdk


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_keeps_only_apis_the_guides_lack_and_writes_atomically(tmp_path, monkeypatch):
    out = tmp_path / "data" / "ncp_sdk_apis.txt"
    monkeypatch.setattr(rsa, "OUT", out)
    monkeypatch.setattr(rsa, "ROOT", tmp_path)
    assert rsa.main(["--sdk", str(_sdk(tmp_path))]) == 0
    rows = [line for line in out.read_text(encoding="utf-8").splitlines() if not line.startswith("#")]
    assert rows == ["vserver Post /noSuchGuideAction"]
    assert [p.name for p in out.parent.iterdir()] == ["ncp_sdk_apis.txt"]  # no temporary file left


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_a_failed_write_keeps_the_old_list(tmp_path, monkeypatch):
    out = tmp_path / "ncp_sdk_apis.txt"
    out.write_text("old", encoding="utf-8")
    monkeypatch.setattr(rsa, "OUT", out)
    monkeypatch.setattr(rsa, "ROOT", tmp_path)

    def broken(*_a):
        raise OSError("disk full")

    sdk = _sdk(tmp_path)
    monkeypatch.setattr(rsa.write_atomic.__globals__["os"], "replace", broken)
    with pytest.raises(OSError):
        rsa.main(["--sdk", str(sdk)])
    assert out.read_text(encoding="utf-8") == "old"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ncp_sdk_apis.txt", "sdk"]
