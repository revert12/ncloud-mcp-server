"""Client behaviour against a mocked NCP gateway (no network)."""

import asyncio
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from ncp_mcp import client
from ncp_mcp.client import CallError, call
from ncp_mcp.config import Profile

PUB = Profile("test-pub", "pub", "AK", "SK")
SERVERS = [{"serverInstanceNo": str(i), "serverName": f"s{i}"} for i in range(1, 6)]


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def _nosleep(_):
        return None

    monkeypatch.setattr(client, "_sleep", _nosleep)
    for v in ("NCP_ALLOW_WRITE", "NCP_WRITE_ALLOWLIST", "NCP_MCP_EXTRA_SERVICES"):
        monkeypatch.delenv(v, raising=False)


def run(handler, **kw):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await call(http, PUB, **kw)

    return asyncio.run(go())


def server_list_handler(cap=None, log=None):
    """Mimic getServerInstanceList: no pageNo -> all (or first `cap`) with totalRows=total;
    pageNo -> that page, totalRows = items on the page; pageNo 0 and 1 = first page."""

    def handler(req: httpx.Request):
        q = {k: v[0] for k, v in parse_qs(urlsplit(str(req.url)).query).items()}
        if log is not None:
            log.append(q)
        if "pageNo" in q:
            size = int(q["pageSize"])
            start = (max(int(q["pageNo"]), 1) - 1) * size
            items = SERVERS[start:start + size]
            body = {"totalRows": len(items), "serverInstanceList": items}
        else:
            items = SERVERS if cap is None else SERVERS[:cap]
            body = {"totalRows": len(SERVERS), "serverInstanceList": items}
        return httpx.Response(200, json={"getServerInstanceListResponse": body})

    return handler


def items_of(r):
    return r["data"]["getServerInstanceListResponse"]["serverInstanceList"]


# ---- paging -------------------------------------------------------------------------

def test_paging_complete_in_one_response():
    r = run(server_list_handler(), service="vserver", action="getServerInstanceList")
    # 0.9.0: a list complete in the first response carries no 'paging' (nor 'pages').
    assert "paging" not in r and "pages" not in r and "truncated" not in r
    assert len(items_of(r)) == 5


def test_paging_refetches_when_server_caps_results():
    log = []
    r = run(server_list_handler(cap=2, log=log), service="vserver", action="getServerInstanceList")
    assert r["paging"] == {"auto": True, "complete": True, "pages": 3, "returned": 5, "total": 5}
    assert [s["serverInstanceNo"] for s in items_of(r)] == ["1", "2", "3", "4", "5"]
    assert [q.get("pageNo") for q in log[1:]] == ["1", "2", "3"]   # starts at page 1, no skip
    assert "truncated" not in r


def test_paging_reports_incomplete_at_page_limit(monkeypatch):
    monkeypatch.setattr(client, "MAX_PAGES", 1)
    r = run(server_list_handler(cap=2), service="vserver", action="getServerInstanceList")
    assert r["paging"]["complete"] is False
    assert r["truncated"]["returned"] == 2 and r["truncated"]["total"] == 5


def test_paging_explicit_page_is_marked_partial():
    r = run(server_list_handler(), service="vserver", action="getServerInstanceList",
            params={"pageNo": 2, "pageSize": 2})
    assert r["paging"]["auto"] is False and r["paging"]["complete"] is False
    assert "one page only" in r["paging"]["reason"]


def test_paging_disabled():
    r = run(server_list_handler(cap=2), service="vserver", action="getServerInstanceList",
            paginate=False)
    assert r["paging"]["complete"] is False and r["truncated"]["reason"] == "paginate=false"


def test_rest_paging_follows_has_next():
    def handler(req):
        q = {k: v[0] for k, v in parse_qs(urlsplit(str(req.url)).query).items()}
        page = int(q.get("page", 0))
        size = int(q.get("size", 2))
        chunk = SERVERS[page * size:(page + 1) * size]
        return httpx.Response(200, json={
            "page": page, "items": chunk, "totalItems": len(chunk),
            "hasNext": (page + 1) * size < len(SERVERS)})

    r = run(handler, service="subaccount", action="/sub-accounts")
    assert r["paging"]["complete"] is True and r["paging"]["pages"] == 3
    assert len(r["data"]["items"]) == 5


def test_unknown_list_shape_reports_incomplete():
    def handler(req):
        return httpx.Response(200, json={"contents": SERVERS[:2], "totalElements": 5, "pageNo": 0})

    r = run(handler, service="vserver", action="getRegionList")
    assert r["paging"]["complete"] is False and r["truncated"]["total"] == 5


# ---- retries ------------------------------------------------------------------------

def test_read_retries_on_429_then_succeeds():
    calls = []

    def handler(req):
        calls.append(req.headers["x-ncp-apigw-timestamp"])
        if len(calls) == 1:
            return httpx.Response(429, json={"error": {"errorCode": "420"}})
        return httpx.Response(200, json={"getRegionListResponse": {"totalRows": 0, "regionList": []}})

    r = run(handler, service="vserver", action="getRegionList")
    assert r["status"] == 200 and r["attempts"] == 2
    assert all(calls)  # every attempt is signed with its own timestamp header


def test_read_gives_up_after_retries_on_503():
    n = []

    def handler(req):
        n.append(1)
        return httpx.Response(503, json={"error": "Endpoint Error"})

    r = run(handler, service="vserver", action="getRegionList")
    assert r["status"] == 503 and len(n) == 1 + client.RETRIES


def test_read_retries_timeout():
    n = []

    def handler(req):
        n.append(1)
        if len(n) == 1:
            raise httpx.ReadTimeout("slow", request=req)
        return httpx.Response(200, json={"getRegionListResponse": {"totalRows": 0, "regionList": []}})

    assert run(handler, service="vserver", action="getRegionList")["status"] == 200


def test_write_is_never_retried(monkeypatch):
    monkeypatch.setenv("NCP_ALLOW_WRITE", "true")
    monkeypatch.setenv("NCP_WRITE_ALLOWLIST", "vserver:stopServerInstances")
    n = []

    def handler(req):
        n.append(1)
        return httpx.Response(503, json={})

    r = run(handler, service="vserver", action="stopServerInstances", mode="write")
    assert r["status"] == 503 and len(n) == 1


def test_write_timeout_reports_unknown_outcome(monkeypatch):
    monkeypatch.setenv("NCP_ALLOW_WRITE", "true")
    monkeypatch.setenv("NCP_WRITE_ALLOWLIST", "vserver:stopServerInstances")

    def handler(req):
        raise httpx.ReadTimeout("slow", request=req)

    with pytest.raises(CallError, match="may or may not have been applied"):
        run(handler, service="vserver", action="stopServerInstances", mode="write")


# ---- allowlists ---------------------------------------------------------------------

def ok_handler(req):
    return httpx.Response(200, json={})


def test_unknown_service_rejected_before_network():
    def handler(req):
        raise AssertionError("must not send")

    with pytest.raises(CallError, match="allowlist"):
        run(handler, service="madeupservice", action="getX")


def test_extra_service_env(monkeypatch):
    monkeypatch.setenv("NCP_MCP_EXTRA_SERVICES", "pub:madeupservice")
    assert run(ok_handler, service="madeupservice", action="getX")["status"] == 200


def test_write_requires_allowlist_entry(monkeypatch):
    monkeypatch.setenv("NCP_ALLOW_WRITE", "true")

    def handler(req):
        raise AssertionError("must not send")

    with pytest.raises(CallError, match="NCP_WRITE_ALLOWLIST"):
        run(handler, service="vserver", action="terminateServerInstances", mode="write")
    monkeypatch.setenv("NCP_WRITE_ALLOWLIST", "vserver:stopServerInstances")
    with pytest.raises(CallError, match="NCP_WRITE_ALLOWLIST"):
        run(handler, service="vserver", action="terminateServerInstances", mode="write")


def test_read_mode_blocks_write_actions():
    def handler(req):
        raise AssertionError("must not send")

    with pytest.raises(CallError, match="write operation"):
        run(handler, service="vserver", action="terminateServerInstances")


@pytest.mark.parametrize(
    "action",
    ["terminateserverinstances", "TerminateServerInstances", "terminateServerInstances/x",
     "getServerInstanceList/terminate"],
)
def test_read_mode_blocks_unproven_shared_actions(action):
    def handler(req):
        raise AssertionError("must not send")

    with pytest.raises(CallError, match="write operation"):
        run(handler, service="vserver", action=action)


@pytest.mark.parametrize(
    "service,action",
    [("vserver", "getRootPassword"), ("vserver", "getRootPasswordServerInstanceList"),
     ("vnks", "/clusters/abc/kubeconfig")],
)
def test_read_mode_blocks_sensitive_actions(service, action):
    def handler(req):
        raise AssertionError("must not send")

    with pytest.raises(CallError, match="credentials"):
        run(handler, service=service, action=action)


def test_sensitive_action_allowed_only_via_write_allowlist(monkeypatch):
    monkeypatch.setenv("NCP_ALLOW_WRITE", "true")
    with pytest.raises(CallError, match="NCP_WRITE_ALLOWLIST"):
        run(ok_handler, service="vserver", action="getRootPassword", mode="write")
    monkeypatch.setenv("NCP_WRITE_ALLOWLIST", "vserver:getRootPassword")
    assert run(ok_handler, service="vserver", action="getRootPassword", mode="write")["status"] == 200


# ---- input validation ---------------------------------------------------------------

@pytest.mark.parametrize("kw", [
    {"params": ["not", "a", "dict"]},
    {"fields": "serverName"},
    {"params": {"x": object()}},
    {"action": "getX?evil=1"},
    {"action": "/a/../b"},
])
def test_bad_inputs_raise_callerror(kw):
    args = {"service": "vserver", "action": "getRegionList", **kw}
    with pytest.raises(CallError):
        run(ok_handler, **args)


@pytest.mark.parametrize("params", [
    {"pageSize": "abc"}, {"pageSize": 0}, {"pageSize": True}, {"pageSize": 2.5},
    {"pageNo": -1}, {"size": "x"}, {"page": -1},
])
def test_bad_paging_params_rejected_before_network(params):
    def handler(req):
        raise AssertionError("must not send")

    with pytest.raises(CallError, match=f"'{next(iter(params))}' must be an integer"):
        run(handler, service="vserver", action="getServerInstanceList", params=params)


@pytest.mark.parametrize("params", [{"pageNo": 0, "pageSize": 2}, {"pageSize": "2"}, {"page": 0}])
def test_valid_paging_params_accepted(params):
    run(server_list_handler(), service="vserver", action="getServerInstanceList", params=params)


def test_paginate_must_be_bool():
    with pytest.raises(CallError, match="paginate"):
        run(ok_handler, service="vserver", action="getRegionList", paginate="false")


# ---- result size cap ----------------------------------------------------------------

def big_list_handler(n=200):
    def handler(req):
        items = [{"serverInstanceNo": str(i), "memo": "x" * 500} for i in range(n)]
        return httpx.Response(200, json={"getServerInstanceListResponse":
                                         {"totalRows": n, "serverInstanceList": items}})
    return handler


def test_large_list_is_trimmed_to_limit():
    r = run(big_list_handler(), service="vserver", action="getServerInstanceList", max_chars=20_000)
    assert len(json.dumps(r, ensure_ascii=False)) <= 20_000
    kept = len(items_of(r))
    assert 0 < kept < 200
    assert r["truncated"]["returned"] == kept and r["truncated"]["total"] == 200
    assert "fields" in r["truncated"]["reason"]
    assert r["paging"]["complete"] is False


def test_small_result_is_untouched():
    r = run(server_list_handler(), service="vserver", action="getServerInstanceList", max_chars=20_000)
    assert "truncated" not in r and len(items_of(r)) == 5


def test_non_list_result_is_cut_as_text():
    def handler(req):
        return httpx.Response(200, json={"blob": "y" * 50_000})

    r = run(handler, service="vserver", action="getRegionList", max_chars=20_000)
    assert len(json.dumps(r, ensure_ascii=False)) <= 20_000
    assert isinstance(r["data"], str) and "cut JSON text" in r["truncated"]["reason"]


# ---- write allowlist methods --------------------------------------------------------

@pytest.mark.parametrize("allow,method,action,ok", [
    # shared gateway: GET and POST are the same call, either entry form allows both
    ("vserver:stopServerInstances", "GET", "stopServerInstances", True),
    ("vserver:stopServerInstances", "POST", "stopServerInstances", True),
    ("POST vserver:stopServerInstances", "GET", "stopServerInstances", True),
    ("vserver:stopServerInstances", "DELETE", "stopServerInstances", False),
    ("vserver:stopServerInstances", "POST", "startServerInstances", False),
    # REST services: methods are distinct
    ("POST subaccount:/sub-accounts", "POST", "/sub-accounts", True),
    ("POST subaccount:/sub-accounts", "POST", "sub-accounts", True),
    ("post subaccount:sub-accounts", "POST", "/sub-accounts", True),
    ("POST subaccount:/sub-accounts", "DELETE", "/sub-accounts", False),
    ("subaccount:/sub-accounts", "POST", "/sub-accounts", False),
    ("DELETE subaccount:/sub-accounts/1", "DELETE", "/sub-accounts/1", True),
])
def test_write_allowlist_matches_method(monkeypatch, allow, method, action, ok):
    monkeypatch.setenv("NCP_ALLOW_WRITE", "true")
    monkeypatch.setenv("NCP_WRITE_ALLOWLIST", allow)
    service = "vserver" if "vserver" in allow else "subaccount"
    if ok:
        assert run(ok_handler, service=service, action=action, method=method, mode="write")["status"] == 200
    else:
        with pytest.raises(CallError, match="NCP_WRITE_ALLOWLIST"):
            run(ok_handler, service=service, action=action, method=method, mode="write")


def test_shared_post_read_goes_to_ncp_read(monkeypatch):
    monkeypatch.setenv("NCP_ALLOW_WRITE", "true")
    with pytest.raises(CallError, match="use ncp_read"):
        run(ok_handler, service="vserver", action="getServerInstanceList", method="POST", mode="write")


def test_shared_block_message_suggests_entry_without_method(monkeypatch):
    monkeypatch.setenv("NCP_ALLOW_WRITE", "true")
    with pytest.raises(CallError, match="'vserver:/stopServerInstances'"):
        run(ok_handler, service="vserver", action="stopServerInstances", method="POST", mode="write")


# ---- ncp_read (server layer) -------------------------------------------------

def test_read_isolates_failures(monkeypatch, tmp_path):
    cfg = tmp_path / "configure"
    cfg.write_text("[test-pub]\nncloud_access_key_id = AK\nncloud_secret_access_key = SK\n"
                   "ncloud_zone = pub\n", encoding="utf-8")
    monkeypatch.setenv("NCP_MCP_CONFIG", str(cfg))
    for v in ("NCLOUD_ACCESS_KEY", "NCLOUD_SECRET_KEY", "NCLOUD_ZONE"):
        monkeypatch.delenv(v, raising=False)
    from ncp_mcp import server

    def handler(req):
        if "boom" in str(req.url):
            raise RuntimeError("unexpected")
        return httpx.Response(200, json={"getRegionListResponse": {"totalRows": 0, "regionList": []}})

    monkeypatch.setattr(server, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    out = asyncio.run(server.ncp_read([
        {"service": "vserver", "action": "getRegionList"},
        "not-a-dict",
        {"service": "vserver", "action": "getRegionList", "params": "bad"},
        {"service": "madeupservice", "action": "getX"},
        {"service": "vserver", "action": "getRegionList", "params": {"boom": 1}},
        {"service": "vserver", "action": "getRegionList", "method": "POST"},
        {"service": "vserver", "action": "getRegionList"},
        {"service": "vserver", "action": "getRegionList", "paginate": "false"},
    ]))
    assert out["count"] == 8 and out["failed"] == 6
    assert [r["index"] for r in out["results"]] == list(range(8))
    assert out["results"][0]["status"] == 200 and out["results"][6]["status"] == 200
    assert "internal error (RuntimeError)" in out["results"][4]["error"]
    assert "JSON boolean" in out["results"][7]["error"]
    assert json.dumps(out).find("SK") == -1


def test_read_reads_config_once(monkeypatch, tmp_path):
    cfg = tmp_path / "configure"
    cfg.write_text("[test-pub]\nncloud_access_key_id = AK\nncloud_secret_access_key = SK\n"
                   "ncloud_zone = pub\n", encoding="utf-8")
    monkeypatch.setenv("NCP_MCP_CONFIG", str(cfg))
    for v in ("NCLOUD_ACCESS_KEY", "NCLOUD_SECRET_KEY", "NCLOUD_ZONE"):
        monkeypatch.delenv(v, raising=False)
    from ncp_mcp import server

    reads = []
    real = server.load_profiles

    def counting():
        reads.append(1)
        return real()

    monkeypatch.setattr(server, "load_profiles", counting)
    monkeypatch.setattr(server, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json={"getRegionListResponse": {"totalRows": 0, "regionList": []}})
    )))
    out = asyncio.run(server.ncp_read(
        [{"service": "vserver", "action": "getRegionList"}] * 10
        + [{"service": "vserver", "action": "getRegionList", "profile": "nope-pub"}]
    ))
    assert len(reads) == 1
    assert out["count"] == 11 and out["failed"] == 1
    assert "unknown profile 'nope-pub'" in out["results"][10]["error"]


def _one_profile(monkeypatch, tmp_path):
    cfg = tmp_path / "configure"
    cfg.write_text("[test-pub]\nncloud_access_key_id = AK\nncloud_secret_access_key = SK\n"
                   "ncloud_zone = pub\n", encoding="utf-8")
    monkeypatch.setenv("NCP_MCP_CONFIG", str(cfg))
    for v in ("NCLOUD_ACCESS_KEY", "NCLOUD_SECRET_KEY", "NCLOUD_ZONE"):
        monkeypatch.delenv(v, raising=False)


def test_read_tools_are_merged():
    from ncp_mcp import server

    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert {"ncp_profiles", "ncp_read"} <= names
    assert not names & {"ncp_call", "ncp_batch"}


def test_read_single_call_gets_whole_budget(monkeypatch, tmp_path):
    _one_profile(monkeypatch, tmp_path)
    from ncp_mcp import server

    seen = []
    real = server.call

    async def spy(*args, **kwargs):
        seen.append(kwargs["max_chars"])
        return await real(*args, **kwargs)

    monkeypatch.setattr(server, "call", spy)
    monkeypatch.setattr(server, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json={"getRegionListResponse": {"totalRows": 0, "regionList": []}})
    )))
    one = asyncio.run(server.ncp_read([{"service": "vserver", "action": "getRegionList"}]))
    assert one["count"] == 1 and one["failed"] == 0 and one["results"][0]["status"] == 200
    assert seen == [server.MAX_RESULT_CHARS]


def test_read_rejects_empty_and_too_many():
    from ncp_mcp import server

    assert "non-empty" in asyncio.run(server.ncp_read([]))["error"]
    many = [{"service": "vserver", "action": "getRegionList"}] * (server.MAX_CALLS + 1)
    assert "at most" in asyncio.run(server.ncp_read(many))["error"]


# ---- issue #10: list shapes without totalRows / items+hasNext -----------------------

def test_fields_apply_to_a_lone_top_level_list():
    def handler(req):
        return httpx.Response(200, json={"clusters": [{"uuid": "a", "name": "c1", "k8sVersion": "1.30"}]})

    r = run(handler, service="vnks", action="/clusters", fields=["name"])
    assert r["data"] == {"clusters": [{"name": "c1"}]} and "fields_note" not in r
    assert r["paging"]["complete"] is None and "truncated" not in r


def test_fields_and_total_one_level_down():
    def handler(req):
        return httpx.Response(200, json={"result": {"total": 3, "repository": [
            {"id": 1, "name": "r1"}, {"id": 2, "name": "r2"}]}})

    r = run(handler, service="sourcecommit", action="/repository", fields=["name"])
    assert r["data"]["result"]["repository"] == [{"name": "r1"}, {"name": "r2"}]
    assert r["paging"]["complete"] is False and r["truncated"]["total"] == 3


def test_detail_object_with_a_list_gets_no_paging():
    def handler(req):
        return httpx.Response(200, json={"cluster": {"uuid": "a", "name": "c1", "nodePool": [1, 2]}})

    assert "paging" not in run(handler, service="vnks", action="/clusters/a")


def test_fields_note_when_no_single_list():
    def handler(req):
        return httpx.Response(200, json={"a": [1], "b": [2]})

    assert "fields ignored" in run(handler, service="vnks", action="/clusters", fields=["x"])["fields_note"]


# ---- issue #8: 400/404 point to the docs ---------------------------------------------

def test_404_suggests_the_documented_path():
    def handler(req):
        return httpx.Response(404, json={"error": "not found"})

    r = run(handler, service="billing", action="getContractSummaryList")
    assert r["status"] == 404 and "/cost/getContractSummaryList" in r["hint"]


def test_400_on_a_documented_action_points_to_ncp_get_doc():
    def handler(req):
        return httpx.Response(400, json={"error": "Required field is not specified"})

    r = run(handler, service="billing", action="/cost/getContractSummaryList")
    assert "ncp_get_doc service=billing action=/cost/getContractSummaryList" in r["hint"]


# ---- issue #12: Classic server in the government zone --------------------------------

def test_gov_classic_server_is_allowed():
    gov = Profile("test-gov", "gov", "AK", "SK")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as http:
            return await call(http, gov, service="server", action="getAccessControlGroupList")

    r = asyncio.run(go())
    assert r["host"] == "ncloud.apigw.gov-ntruss.com"
    assert r["request"].startswith("GET /server/v2/")


# ---- 0.8.3: size cap with small items, concurrency, compact text, damaged docs spec ----

def small_items_handler(n, total=None):
    def handler(req):
        items = [{"serverInstanceNo": str(i), "serverName": f"s{i}", "privateIp": "10.0.0.1",
                  "zoneCode": "KR-1"} for i in range(n)]
        return httpx.Response(200, json={"getServerInstanceListResponse":
                                         {"totalRows": total or n, "serverInstanceList": items}})
    return handler


@pytest.mark.parametrize("n", [1200, 1400, 1600])
def test_list_of_small_items_is_trimmed_not_cut_to_text(n):
    # 'truncated' and paging.complete=false used to be added after the item search, pushing
    # the result over the limit again; it then fell back to cut JSON text.
    r = run(small_items_handler(n), service="vserver", action="getServerInstanceList", max_chars=20_000)
    assert len(json.dumps(r, ensure_ascii=False)) <= 20_000
    kept = len(items_of(r))
    assert 0 < kept < n
    assert r["truncated"]["returned"] == kept == r["paging"]["returned"]
    assert r["truncated"]["total"] == n == r["paging"]["total"]
    assert r["paging"]["complete"] is False


def test_trim_keeps_as_many_items_as_fit():
    r = run(small_items_handler(1400), service="vserver", action="getServerInstanceList", max_chars=20_000)
    one_more = json.loads(json.dumps(r))
    items_of(one_more).append(items_of(one_more)[-1])
    assert len(json.dumps(one_more, ensure_ascii=False)) > 20_000


def test_trim_after_auto_paging_and_with_fields():
    many = [{"serverInstanceNo": str(i), "serverName": f"s{i}", "memo": "m" * 40} for i in range(3000)]

    def handler(req):
        q = {k: v[0] for k, v in parse_qs(urlsplit(str(req.url)).query).items()}
        if "pageNo" in q:
            size, start = int(q["pageSize"]), (int(q["pageNo"]) - 1) * int(q["pageSize"])
            items = many[start:start + size]
            return httpx.Response(200, json={"getServerInstanceListResponse":
                                             {"totalRows": len(items), "serverInstanceList": items}})
        return httpx.Response(200, json={"getServerInstanceListResponse":
                                         {"totalRows": len(many), "serverInstanceList": many[:1000]}})

    r = run(handler, service="vserver", action="getServerInstanceList", max_chars=20_000,
            fields=["serverName"])
    assert r["paging"]["pages"] == 3 and r["paging"]["auto"] is True
    kept = items_of(r)
    assert kept[0] == {"serverName": "s0"} and 0 < len(kept) < 3000
    assert r["truncated"]["returned"] == len(kept) == r["paging"]["returned"]
    assert r["truncated"]["total"] == 3000 and r["paging"]["complete"] is False
    assert len(json.dumps(r, ensure_ascii=False)) <= 20_000


def _concurrency_peak(monkeypatch, tmp_path, limit, calls=20):
    _one_profile(monkeypatch, tmp_path)
    from ncp_mcp import server

    monkeypatch.setattr(client, "MAX_CONCURRENCY", limit)
    monkeypatch.setattr(client, "_sem", None)
    state = {"now": 0, "peak": 0}

    async def handler(req):
        state["now"] += 1
        state["peak"] = max(state["peak"], state["now"])
        await asyncio.sleep(0.02)
        state["now"] -= 1
        return httpx.Response(200, json={"getRegionListResponse": {"totalRows": 0, "regionList": []}})

    monkeypatch.setattr(server, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    out = asyncio.run(server.ncp_read([{"service": "vserver", "action": "getRegionList"}] * calls))
    assert out["failed"] == 0
    return state["peak"]


@pytest.mark.parametrize("limit", [1, 3, 8, 12])
def test_ncp_read_runs_as_many_requests_as_the_concurrency_setting(monkeypatch, tmp_path, limit):
    # ncp_read used to hold its own fixed limit of 5 on top of NCP_MCP_CONCURRENCY.
    assert _concurrency_peak(monkeypatch, tmp_path, limit) == limit


def test_concurrency_environment_variable_is_applied(tmp_path):
    import os
    import subprocess
    import sys

    cfg = tmp_path / "configure"
    cfg.write_text("[test-pub]\nncloud_access_key_id = AK\nncloud_secret_access_key = SK\n"
                   "ncloud_zone = pub\n", encoding="utf-8")
    script = """
import asyncio, httpx
from ncp_mcp import server
state = {"now": 0, "peak": 0}
async def handler(req):
    state["now"] += 1
    state["peak"] = max(state["peak"], state["now"])
    await asyncio.sleep(0.02)
    state["now"] -= 1
    return httpx.Response(200, json={"getRegionListResponse": {"totalRows": 0, "regionList": []}})
server._http = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
out = asyncio.run(server.ncp_read([{"service": "vserver", "action": "getRegionList"}] * 20))
assert out["failed"] == 0, out
print(state["peak"])
"""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NCLOUD_", "NCP_"))}
    env.update(NCP_MCP_CONFIG=str(cfg), NCP_MCP_CONCURRENCY="9")
    done = subprocess.run([sys.executable, "-c", script], check=False, env=env, capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "9"


def test_tool_text_is_compact_json_and_schema_is_unchanged(monkeypatch, tmp_path):
    _one_profile(monkeypatch, tmp_path)
    from ncp_mcp import server

    monkeypatch.setattr(server, "_http", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(server_list_handler())))
    r = asyncio.run(server.mcp.call_tool("ncp_read", {"calls": [
        {"service": "vserver", "action": "getServerInstanceList"}]}))
    text = r.content[0].text
    assert "\n" not in text and not text.startswith("{ ")
    assert json.loads(text) == r.structured_content
    assert r.structured_content["results"][0]["status"] == 200
    assert not r.is_error
    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    for name in ("ncp_profiles", "ncp_search_docs", "ncp_get_doc", "ncp_read"):
        assert tools[name].output_schema == {"additionalProperties": True, "type": "object",
                                             "title": f"{name}DictOutput"}
    found = asyncio.run(server.mcp.call_tool("ncp_search_docs", {"query": "server instance list"}))
    assert "\n" not in found.content[0].text
    assert json.loads(found.content[0].text) == found.structured_content
    # The module functions themselves still return the dict.
    assert isinstance(asyncio.run(server.ncp_search_docs("server")), dict)


def test_damaged_docs_spec_keeps_the_api_error(monkeypatch, tmp_path):
    from ncp_mcp import docs

    bad = tmp_path / "ncp_docs.json"
    bad.write_text('{"format": 1, "docs": [', encoding="utf-8")
    monkeypatch.setattr(docs, "SPEC", bad)
    docs._docs.cache_clear()
    try:
        r = run(lambda req: httpx.Response(404, json={"error": "not found"}),
                service="billing", action="getContractSummaryList")
    finally:
        docs._docs.cache_clear()
    assert r["status"] == 404 and r["error"] == {"error": "not found"}
    assert "hint" not in r


# ---- 0.9.0: shorter ncp_read results, table format -------------------------------------

REGIONS = {"getRegionListResponse": {"requestId": "req-1", "returnCode": "0",
                                     "returnMessage": "success", "totalRows": 1,
                                     "regionList": [{"regionCode": "KR", "regionName": "Korea"}]}}


def regions_handler(req):
    return httpx.Response(200, json=REGIONS)


def _profiles(monkeypatch, tmp_path, *names):
    cfg = tmp_path / "configure"
    cfg.write_text("".join(f"[{n}]\nncloud_access_key_id = AK\nncloud_secret_access_key = SK\n"
                           f"ncloud_zone = {n.rsplit('-', 1)[1]}\n" for n in names), encoding="utf-8")
    monkeypatch.setenv("NCP_MCP_CONFIG", str(cfg))
    for v in ("NCLOUD_ACCESS_KEY", "NCLOUD_SECRET_KEY", "NCLOUD_ZONE"):
        monkeypatch.delenv(v, raising=False)


def _read(monkeypatch, handler, calls, **kw):
    from ncp_mcp import server

    monkeypatch.setattr(server, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return asyncio.run(server.ncp_read(calls, **kw))


def test_read_result_gives_host_and_path_without_read_only():
    r = run(regions_handler, service="vserver", action="getRegionList")
    assert r["host"] == "ncloud.apigw.ntruss.com"
    assert r["request"] == "GET /vserver/v2/getRegionList"
    assert "read_only" not in r and "pages" not in r and "paging" not in r
    assert r["data"] == REGIONS  # the API's own body, requestId and returnCode included


def test_write_result_keeps_full_url_and_read_only(monkeypatch):
    monkeypatch.setenv("NCP_ALLOW_WRITE", "true")
    monkeypatch.setenv("NCP_WRITE_ALLOWLIST", "vserver:stopServerInstances")
    r = run(ok_handler, service="vserver", action="stopServerInstances", mode="write")
    assert r["request"] == "GET https://ncloud.apigw.ntruss.com/vserver/v2/stopServerInstances"
    assert r["read_only"] is False and "host" not in r and "pages" not in r


def test_ncp_read_lifts_shared_profile_zone_and_host(monkeypatch, tmp_path):
    _profiles(monkeypatch, tmp_path, "test-pub")
    out = _read(monkeypatch, regions_handler,
                [{"service": "vserver", "action": "getRegionList"}] * 3
                + [{"service": "vserver", "action": "getRegionList", "profile": "nope-pub"}])
    assert out["profile"] == "test-pub" and out["zone"] == "pub"
    assert out["host"] == "ncloud.apigw.ntruss.com"
    assert list(out) == ["count", "failed", "profile", "zone", "host", "results"]
    for r in out["results"][:3]:
        assert set(r) == {"index", "request", "status", "data"}
        assert r["data"] == REGIONS
    assert "unknown profile 'nope-pub'" in out["results"][3]["error"]


def test_ncp_read_keeps_differing_values_per_result(monkeypatch, tmp_path):
    _profiles(monkeypatch, tmp_path, "test-pub", "other-pub", "test-gov")
    region = {"service": "vserver", "action": "getRegionList"}
    out = _read(monkeypatch, regions_handler, [dict(region, profile="test-pub"),
                                               dict(region, profile="other-pub")])
    assert "profile" not in out and out["zone"] == "pub" and out["host"] == "ncloud.apigw.ntruss.com"
    assert [r["profile"] for r in out["results"]] == ["test-pub", "other-pub"]
    assert all("zone" not in r and "host" not in r for r in out["results"])

    out = _read(monkeypatch, regions_handler, [dict(region, profile="test-pub"),
                                               dict(region, profile="test-gov")])
    assert not {"profile", "zone", "host"} & set(out)
    assert [(r["profile"], r["zone"], r["host"]) for r in out["results"]] == [
        ("test-pub", "pub", "ncloud.apigw.ntruss.com"),
        ("test-gov", "gov", "ncloud.apigw.gov-ntruss.com")]


def test_ncp_read_lifts_nothing_when_every_call_failed(monkeypatch, tmp_path):
    _profiles(monkeypatch, tmp_path, "test-pub")
    out = _read(monkeypatch, regions_handler, [{"service": "madeupservice", "action": "getX"}])
    assert set(out) == {"count", "failed", "results"} and out["failed"] == 1


def test_ncp_read_hosts_differ_by_service(monkeypatch, tmp_path):
    _profiles(monkeypatch, tmp_path, "test-pub")

    def handler(req):
        if "sub-accounts" in req.url.path:
            return httpx.Response(200, json={"page": 0, "items": [], "totalItems": 0, "hasNext": False})
        return regions_handler(req)

    out = _read(monkeypatch, handler, [{"service": "vserver", "action": "getRegionList"},
                                       {"service": "subaccount", "action": "/sub-accounts"}])
    assert out["profile"] == "test-pub" and "host" not in out
    assert [r["host"] for r in out["results"]] == ["ncloud.apigw.ntruss.com",
                                                   "subaccount.apigw.ntruss.com"]


@pytest.mark.parametrize("kw,complete", [
    ({"paginate": False}, False),
    ({"params": {"pageNo": 1, "pageSize": 2}}, False),
])
def test_incomplete_list_keeps_paging_and_truncated(kw, complete):
    r = run(server_list_handler(cap=2), service="vserver", action="getServerInstanceList", **kw)
    assert r["paging"]["complete"] is complete and r["paging"]["reason"]
    assert r["truncated"]["returned"] == 2


def test_unknown_completeness_keeps_paging():
    r = run(lambda req: httpx.Response(200, json={"clusters": [{"name": "c1"}]}),
            service="vnks", action="/clusters")
    assert r["paging"]["complete"] is None and "completeness unknown" in r["paging"]["reason"]


def test_auto_paged_complete_list_keeps_paging():
    r = run(server_list_handler(cap=2), service="vserver", action="getServerInstanceList")
    assert r["paging"] == {"auto": True, "complete": True, "pages": 3, "returned": 5, "total": 5}


def test_trimmed_complete_list_keeps_paging_complete_false():
    # The first response held the whole list, but the size cap cut it: 'paging' must stay.
    r = run(big_list_handler(), service="vserver", action="getServerInstanceList", max_chars=20_000)
    assert r["paging"]["complete"] is False and r["truncated"]["returned"] == len(items_of(r))


def test_ncp_read_keeps_incomplete_markers(monkeypatch, tmp_path):
    _profiles(monkeypatch, tmp_path, "test-pub")
    out = _read(monkeypatch, server_list_handler(cap=2),
                [{"service": "vserver", "action": "getServerInstanceList", "paginate": False},
                 {"service": "vserver", "action": "getServerInstanceList"}])
    first, second = out["results"]
    assert first["paging"]["complete"] is False and first["truncated"]["reason"] == "paginate=false"
    assert second["paging"]["complete"] is True and "truncated" not in second


# table format

F2 = ["serverName", "serverInstanceStatus.code"]


def test_table_returns_columns_and_rows():
    def handler(req):
        return httpx.Response(200, json={"getServerInstanceListResponse": {
            "requestId": "r", "totalRows": 2, "serverInstanceList": [
                {"serverName": "a", "serverInstanceStatus": {"code": "RUN"}, "memo": "x"},
                {"serverName": "b"}]}})

    r = run(handler, service="vserver", action="getServerInstanceList", fields=F2, table=True)
    body = r["data"]["getServerInstanceListResponse"]
    assert body["serverInstanceList"] == {"columns": F2, "rows": [["a", "RUN"], ["b", None]]}
    assert body["requestId"] == "r" and body["totalRows"] == 2
    assert "paging" not in r and "truncated" not in r


def test_table_default_is_object_list():
    r = run(server_list_handler(), service="vserver", action="getServerInstanceList", fields=["serverName"])
    assert items_of(r)[0] == {"serverName": "s1"}


@pytest.mark.parametrize("kw,match", [
    ({"table": True}, "needs 'fields'"),
    ({"table": True, "fields": []}, "needs 'fields'"),
    ({"table": "true", "fields": ["serverName"]}, "JSON boolean"),
])
def test_table_input_errors_before_network(kw, match):
    def handler(req):
        raise AssertionError("must not send")

    with pytest.raises(CallError, match=match):
        run(handler, service="vserver", action="getServerInstanceList", **kw)


def test_ncp_read_table_errors_and_key(monkeypatch, tmp_path):
    _profiles(monkeypatch, tmp_path, "test-pub")
    out = _read(monkeypatch, server_list_handler(), [
        {"service": "vserver", "action": "getServerInstanceList", "table": True},
        {"service": "vserver", "action": "getServerInstanceList", "fields": ["serverName"], "table": True}])
    assert out["failed"] == 1 and "needs 'fields'" in out["results"][0]["error"]
    rows = out["results"][1]["data"]["getServerInstanceListResponse"]["serverInstanceList"]["rows"]
    assert rows == [[f"s{i}"] for i in range(1, 6)]


def test_table_without_a_single_list_is_noted():
    r = run(lambda req: httpx.Response(200, json={"a": [1], "b": [2]}),
            service="vnks", action="/clusters", fields=["x"], table=True)
    assert r["fields_note"].startswith("fields and table ignored") and r["data"] == {"a": [1], "b": [2]}


def table_rows(r):
    return items_of(r)["rows"]


@pytest.mark.parametrize("n", [1400, 3000])
def test_table_rows_are_trimmed_to_limit(n):
    r = run(small_items_handler(n), service="vserver", action="getServerInstanceList", max_chars=20_000,
            fields=["serverName", "privateIp"], table=True)
    assert len(json.dumps(r, ensure_ascii=False)) <= 20_000
    kept = len(table_rows(r))
    assert 0 < kept < n and items_of(r)["columns"] == ["serverName", "privateIp"]
    assert r["truncated"]["returned"] == kept == r["paging"]["returned"]
    assert r["truncated"]["total"] == n == r["paging"]["total"]
    assert r["paging"]["complete"] is False and "fields" in r["truncated"]["reason"]
    one_more = json.loads(json.dumps(r))
    table_rows(one_more).append(table_rows(one_more)[-1])
    assert len(json.dumps(one_more, ensure_ascii=False)) > 20_000


def test_table_keeps_more_rows_than_objects_fit():
    kw = {"service": "vserver", "action": "getServerInstanceList", "max_chars": 20_000,
          "fields": ["serverName", "privateIp", "zoneCode"]}
    objects = len(items_of(run(small_items_handler(3000), **kw)))
    rows = len(table_rows(run(small_items_handler(3000), table=True, **kw)))
    assert rows > objects


def test_table_after_auto_paging_and_trim():
    many = [{"serverInstanceNo": str(i), "serverName": f"s{i}", "memo": "m" * 40} for i in range(3000)]

    def handler(req):
        q = {k: v[0] for k, v in parse_qs(urlsplit(str(req.url)).query).items()}
        if "pageNo" in q:
            size, start = int(q["pageSize"]), (int(q["pageNo"]) - 1) * int(q["pageSize"])
            items = many[start:start + size]
            return httpx.Response(200, json={"getServerInstanceListResponse":
                                             {"totalRows": len(items), "serverInstanceList": items}})
        return httpx.Response(200, json={"getServerInstanceListResponse":
                                         {"totalRows": len(many), "serverInstanceList": many[:1000]}})

    r = run(handler, service="vserver", action="getServerInstanceList", fields=["serverName"],
            table=True)  # default limit: 3000 one-column rows fit whole
    assert r["paging"] == {"auto": True, "complete": True, "pages": 3, "returned": 3000, "total": 3000}
    assert table_rows(r)[0] == ["s0"] and len(table_rows(r)) == 3000 and "truncated" not in r

    r = run(handler, service="vserver", action="getServerInstanceList", fields=["serverName"],
            table=True, max_chars=10_000)
    kept = len(table_rows(r))
    assert 0 < kept < 3000 and r["paging"]["pages"] == 3 and r["paging"]["complete"] is False
    assert r["truncated"]["returned"] == kept == r["paging"]["returned"] and r["truncated"]["total"] == 3000
    assert len(json.dumps(r, ensure_ascii=False)) <= 10_000


def test_table_through_call_tool(monkeypatch, tmp_path):
    _profiles(monkeypatch, tmp_path, "test-pub")
    from ncp_mcp import server

    monkeypatch.setattr(server, "_http", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(server_list_handler())))
    r = asyncio.run(server.mcp.call_tool("ncp_read", {"calls": [
        {"service": "vserver", "action": "getServerInstanceList", "fields": ["serverName"], "table": True}]}))
    out = json.loads(r.content[0].text)
    assert out == r.structured_content and out["host"] == "ncloud.apigw.ntruss.com"
    assert out["results"][0]["data"]["getServerInstanceListResponse"]["serverInstanceList"] == {
        "columns": ["serverName"], "rows": [["s1"], ["s2"], ["s3"], ["s4"], ["s5"]]}
