"""scripts/make_docs_spec.py: input checks, suspicious actions, atomic output (no network)."""

import importlib.util
import json
from pathlib import Path

import pytest

from ncp_mcp import docmap

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "make_docs_spec.py"
_SPEC = importlib.util.spec_from_file_location("make_docs_spec", _PATH)
mds = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mds)

# One guide tree node per zone that docmap connects to vserver.
NODE = {"pub": ["Legacy API", "Compute", "Server (VPC)", "Server"],
        "gov": ["Legacy API", "Compute", "Server (VPC)", "Server"],
        "fin": ["Legacy API", "Compute", "Server", "Server"]}


def op(zone, uri, slug, params=None, method=("GET", "POST")):
    return {"kind": "operation", "path": NODE[zone], "slug": slug, "title": slug,
            "endpoints": [{"method": list(method), "uri": uri}],
            "params": params if params is not None else [{"name": "regionCode", "type": "String",
                                                         "required": "optional", "in": "query"}]}


def full_spec(extra=None, **override):
    zones = {}
    for zone in docmap.NODES:
        docs = [op(zone, "/vserver/v2/getServerInstanceList", f"{zone}-list")]
        docs += (extra or {}).get(zone, [])
        zones[zone] = {"version_slug": "v", "checked_at": "t", "docs": docs}
    return {"format": mds.INPUT_FORMAT, "zones": zones, **override}


@pytest.mark.parametrize("action, why", [
    ("/getServerInstanceList", None),
    ("/clusters/{uuid}/kubeconfig", None),
    ("/sub-accounts/{subAccountId}/groups", None),
    ("/option/version", None),                # '/<word>/v' but no version digit
    ("/vloadbalancer/v2getLoadBalancerListenerList", "service base left in the action"),
    ("/vpc/v2/getRouteTableList", "service base left in the action"),
    ("/clusters/{uuid}/clusters/{uuid}", "path repeats its first half"),
    ("/option/version/option/version", "path repeats its first half"),
    ("/get Server", "invalid action path"),
    ("/a//b", "invalid action path"),
])
def test_suspect(action, why):
    assert mds.suspect(action) == why


def test_suspicious_actions_are_left_out_with_a_warning(capsys):
    extra = {"pub": [op("pub", "/vserver/v2/getX/getX", "pub-twice")]}
    docs, sources = mds.build(full_spec(extra))
    assert ("pub", "/getX/getX") not in {(d["zone"], d["action"]) for d in docs}
    err = capsys.readouterr().err
    assert "pub WARNING path repeats its first half: vserver /getX/getX (pub-twice), left out" in err
    assert "skipped (not this service's URI): pub-twice" not in err
    kept, _ = mds.build(full_spec(extra), keep_suspect=True)
    assert ("pub", "/getX/getX") in {(d["zone"], d["action"]) for d in kept}
    assert set(sources) == set(docmap.NODES)


def test_params_without_a_name_are_left_out(capsys):
    params = [{"name": "regionCode", "type": "String"}, {"type": "String"}, {"name": " ", "in": "query"}]
    extra = {"fin": [op("fin", "/vserver/v2/getZoneList", "fin-zone", params=params)]}
    docs, _ = mds.build(full_spec(extra))
    row = next(d for d in docs if d["slug"] == "fin-zone")
    assert row["params"] == [{"name": "regionCode", "type": "String"}]
    assert capsys.readouterr().err.count("fin WARNING parameter without a name left out: fin-zone") == 2


@pytest.mark.parametrize("full, msg", [
    (full_spec(format=2), "format is 2"),
    ({"zones": {}}, "format is None"),
    (full_spec(zones=None), "no 'zones' object"),
])
def test_bad_input_is_refused(full, msg):
    with pytest.raises(mds.SpecError, match=msg):
        mds.build(full)


def test_missing_zone_or_zone_without_operations_is_refused():
    full = full_spec()
    del full["zones"]["gov"]
    with pytest.raises(mds.SpecError, match=r"zones missing from the full spec: \['gov'\]"):
        mds.build(full)
    full = full_spec()
    full["zones"]["fin"]["docs"] = []
    with pytest.raises(mds.SpecError, match="zone fin: no operations"):
        mds.build(full)


def _broken(zone, change):
    full = full_spec()
    change(full["zones"][zone])
    return full


@pytest.mark.parametrize("full, msg", [
    (_broken("pub", lambda z: z.pop("checked_at")), "zone pub: checked_at is None, not a string"),
    (_broken("gov", lambda z: z.update(docs={})), "zone gov: docs is not a list"),
    (_broken("fin", lambda z: z["docs"].append("x")), r"zone fin: docs\[1\] is not an object"),
    (_broken("pub", lambda z: z["docs"][0].pop("title")), r"docs\[0\] \('pub-list'\) title is None"),
    (_broken("pub", lambda z: z["docs"][0].update(path="Compute")), r"\('pub-list'\) path is 'Compute'"),
    (_broken("pub", lambda z: z["docs"][0].update(path=[1])), "path is not a list of strings"),
    (_broken("gov", lambda z: z["docs"][0]["endpoints"][0].pop("method")), "endpoints are not a list"),
])
def test_a_zone_missing_keys_is_a_spec_error(full, msg):
    with pytest.raises(mds.SpecError, match=msg):
        mds.build(full)


def test_a_zone_with_no_object_and_other_kinds_without_keys(capsys):
    full = full_spec()
    full["zones"]["pub"] = []
    with pytest.raises(mds.SpecError, match="zone pub: not an object"):
        mds.build(full)
    full = full_spec({"pub": [{"kind": "datatype"}, {"kind": "other", "slug": "x"}]})
    docs, _ = mds.build(full)  # only operations need slug, title, path and endpoints
    assert len(docs) == 3


def test_main_writes_nothing_and_exits_1_on_bad_input(tmp_path):
    src, out = tmp_path / "full.json", tmp_path / "out.json"
    out.write_text("old", encoding="utf-8")
    src.write_text(json.dumps(full_spec(format=99)), encoding="utf-8")
    assert mds.main([str(src), "--out", str(out)]) == 1
    assert out.read_text(encoding="utf-8") == "old"
    src.write_text("{not json", encoding="utf-8")
    assert mds.main([str(src), "--out", str(out)]) == 1
    assert out.read_text(encoding="utf-8") == "old"
    assert set(tmp_path.iterdir()) == {src, out}


def test_main_writes_the_spec_atomically(tmp_path):
    src, out = tmp_path / "full.json", tmp_path / "data" / "ncp_docs.json"
    src.write_text(json.dumps(full_spec()), encoding="utf-8")
    assert mds.main([str(src), "--out", str(out)]) == 0
    spec = json.loads(out.read_text(encoding="utf-8"))
    assert spec["format"] == mds.FORMAT and len(spec["docs"]) == 3
    assert [p.name for p in out.parent.iterdir()] == ["ncp_docs.json"]  # no temporary file left


def test_failed_write_keeps_the_old_file(tmp_path, monkeypatch):
    out = tmp_path / "ncp_docs.json"
    out.write_text("old", encoding="utf-8")

    def broken(*_a):
        raise OSError("disk full")

    monkeypatch.setattr(mds.os, "replace", broken)
    with pytest.raises(OSError):
        mds.write_atomic(out, b"new")
    assert out.read_text(encoding="utf-8") == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["ncp_docs.json"]
