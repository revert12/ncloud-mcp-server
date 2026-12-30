import pytest

from ncp_mcp import endpoints, guard
from ncp_mcp.client import CallError, _build_path, flatten_params
from ncp_mcp.shape import find_page, project
from ncp_mcp.signer import make_signature


def test_signature_is_deterministic():
    a = make_signature("GET", "/vserver/v2/getRegionList?responseFormatType=json", "1700000000000", "AK", "SK")
    b = make_signature("get", "/vserver/v2/getRegionList?responseFormatType=json", "1700000000000", "AK", "SK")
    assert a == b
    assert a != make_signature("GET", "/vserver/v2/getRegionList", "1700000000000", "AK", "SK")


@pytest.mark.parametrize(
    "method,action,shared,expected",
    [
        # shared gateway: only a single read-verb camelCase segment is read-only
        ("GET", "/getServerInstanceList", True, True),
        ("GET", "getServerInstanceList/", True, True),
        ("GET", "/terminateServerInstances", True, False),
        ("GET", "/stopServerInstances", True, False),
        ("GET", "/deleteNatGatewayInstance", True, False),
        ("GET", "/terminateserverinstances", True, False),
        ("GET", "/TerminateServerInstances", True, False),
        ("GET", "/GetServerInstanceList", True, False),
        ("GET", "/terminateServerInstances/x", True, False),
        ("GET", "/getServerInstanceList/x", True, False),
        ("GET", "/get", True, False),
        ("GET", "/", True, False),
        # the shared gateway takes GET and POST alike ("GET | POST" in the API docs)
        ("POST", "/getServerInstanceList", True, True),
        ("POST", "/terminateServerInstances", True, False),
        ("PUT", "/getServerInstanceList", True, False),
        ("DELETE", "/getServerInstanceList", True, False),
        # camelCase nouns that look like verbs
        ("GET", "/timeZone", False, True),
        # REST-style services
        ("GET", "/sub-accounts", False, True),
        ("GET", "/sub-accounts/123", False, True),
        ("POST", "/sub-accounts", False, False),
        ("DELETE", "/sub-accounts/123", False, False),
        ("GET", "/cost/getDemandCostList", False, True),
        ("GET", "/cost/deleteDemandCostList", False, False),
        ("GET", "/deleteX/sub-accounts", False, False),
    ],
)
def test_read_only(method, action, shared, expected):
    assert guard.is_read_only(method, action, shared) is expected


@pytest.mark.parametrize(
    "action,expected",
    [
        ("/getRootPassword", True),
        ("/getrootpassword", True),
        ("/getRootPasswordServerInstanceList", True),
        ("/clusters/abc-123/kubeconfig", True),
        ("/getServerInstanceList", False),
        ("/clusters/abc-123", False),
    ],
)
def test_sensitive(action, expected):
    assert guard.is_sensitive(action) is expected


def test_flatten_params():
    got = flatten_params(
        {
            "regionCode": "KR",
            "serverInstanceNoList": ["1", "2"],
            "ruleList": [{"protocolTypeCode": "TCP", "portRange": "22"}],
            "isTrue": True,
            "skip": None,
        }
    )
    assert got == [
        ("regionCode", "KR"),
        ("serverInstanceNoList.1", "1"),
        ("serverInstanceNoList.2", "2"),
        ("ruleList.1.protocolTypeCode", "TCP"),
        ("ruleList.1.portRange", "22"),
        ("isTrue", "true"),
    ]


def test_resolve_zones():
    assert endpoints.resolve("pub", "vserver") == ("ncloud.apigw.ntruss.com", "/vserver/v2")
    assert endpoints.resolve("gov", "vserver") == ("ncloud.apigw.gov-ntruss.com", "/vserver/v2")
    assert endpoints.resolve("pub", "subaccount") == ("subaccount.apigw.ntruss.com", "/api/v1")
    assert endpoints.resolve("pub", "sts") == ("sts.apigw.ntruss.com", "/api/v1")
    assert endpoints.resolve("gov", "subaccount") == ("subaccount.apigw.gov-ntruss.com", "/api/v2")
    assert endpoints.resolve("fin", "billing") == ("billingapi.apigw-pub.fin-ntruss.com", "/billing/v1")
    assert endpoints.resolve("gov", "sts") == ("sts.apigw.gov-ntruss.com", "/api/v1")  # #22
    with pytest.raises(endpoints.NotAllowed):
        endpoints.resolve("fin", "sts")          # not on the fin list
    with pytest.raises(endpoints.NotAllowed):
        endpoints.resolve("pub", "madeupservice")
    assert endpoints.resolve("fin", "vserver")[0] == "fin-ncloud.apigw.fin-ntruss.com"
    with pytest.raises(ValueError):
        endpoints.resolve("pub", "evil.com/x")


def test_build_path_rejects_urls():
    assert _build_path("/vserver/v2", "getRegionList") == "/vserver/v2/getRegionList"
    for bad in ("https://evil.com", "//evil.com", "../x", ""):
        with pytest.raises(CallError):
            _build_path("/vserver/v2", bad)


@pytest.mark.parametrize(
    "name,zone,ok",
    [
        ("mycompany-pub", "pub", True),
        ("customer-a-gov", "gov", True),
        ("bank-fin", "fin", True),
        ("DEFAULT", "pub", False),        # no zone suffix
        ("customer-gov", "pub", False),   # suffix/zone mismatch
        ("customer-pub", "", False),      # zone missing
        ("customer-xyz", "xyz", False),   # invalid zone
        ("Customer-pub", "pub", False),   # uppercase
    ],
)
def test_profile_validation(name, zone, ok):
    from ncp_mcp.config import validate

    assert (validate(name, zone, "AK", "SK") is None) is ok


def test_profile_validation_requires_keys():
    from ncp_mcp.config import validate

    assert validate("a-pub", "pub", "", "SK") is not None


def test_load_profiles_reports_problems(tmp_path, monkeypatch):
    from ncp_mcp.config import load_profiles

    cfg = tmp_path / "configure"
    cfg.write_text(
        "[DEFAULT]\nncloud_access_key_id = AK\nncloud_secret_access_key = SK\n"
        "[good-gov]\nncloud_access_key_id = AK\nncloud_secret_access_key = SK\nncloud_zone = gov\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("NCP_MCP_CONFIG", str(cfg))
    for v in ("NCLOUD_ACCESS_KEY", "NCLOUD_SECRET_KEY", "NCLOUD_ZONE"):
        monkeypatch.delenv(v, raising=False)
    res = load_profiles()
    assert list(res.profiles) == ["good-gov"]
    assert [p["name"] for p in res.problems] == ["DEFAULT"]


_PROFILE = "[a-pub]\nncloud_access_key_id = AK\nncloud_secret_access_key = SK\nncloud_zone = pub\n"


def _load(monkeypatch, cfg):
    from ncp_mcp.config import load_profiles

    monkeypatch.setenv("NCP_MCP_CONFIG", str(cfg))
    for v in ("NCLOUD_ACCESS_KEY", "NCLOUD_SECRET_KEY", "NCLOUD_ZONE"):
        monkeypatch.delenv(v, raising=False)
    return load_profiles()


def test_load_profiles_accepts_a_byte_order_mark(tmp_path, monkeypatch):
    # Windows PowerShell 5.1 "Out-File -Encoding utf8" writes one.
    cfg = tmp_path / "configure"
    cfg.write_bytes(b"\xef\xbb\xbf" + _PROFILE.encode("utf-8"))
    res = _load(monkeypatch, cfg)
    assert list(res.profiles) == ["a-pub"] and res.problems == []


def test_load_profiles_reports_a_file_that_is_not_utf8(tmp_path, monkeypatch):
    cfg = tmp_path / "configure"
    cfg.write_bytes("# 한글 주석\n".encode("cp949") + _PROFILE.encode("utf-8"))
    res = _load(monkeypatch, cfg)
    assert res.profiles == {}
    assert res.problems == [
        {"name": "*", "error": "cannot read configure: not UTF-8 text (save the file as UTF-8)"}]


def test_load_profiles_reports_a_file_that_cannot_be_opened(tmp_path, monkeypatch):
    from pathlib import Path

    cfg = tmp_path / "configure"
    cfg.write_text(_PROFILE, encoding="utf-8")

    def denied(self, *a, **k):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "read_text", denied)
    res = _load(monkeypatch, cfg)
    assert res.profiles == {}
    assert res.problems == [{"name": "*", "error": "cannot read configure: PermissionError"}]


def test_project_fields():
    items = [{"serverName": "a", "status": {"code": "RUN", "codeName": "x"}, "ip": "1"}]
    assert project(items, ["serverName", "status.code", "missing"]) == [
        {"serverName": "a", "status.code": "RUN", "missing": None}
    ]


def test_find_page():
    data = {"getXListResponse": {"totalRows": 3, "returnCode": "0", "xList": [1, 2]}}
    _node, key, total = find_page(data)
    assert key == "xList" and total == 3
