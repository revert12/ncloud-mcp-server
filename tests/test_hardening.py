"""0.9.1: guard variants, configuration warnings, call-path failures, shared client, audit log.

Every request goes to a fake gateway (httpx.MockTransport); conftest.py refuses real ones.
"""

import asyncio
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from ncp_mcp import client, config, endpoints, guard
from ncp_mcp.client import CallError, call
from ncp_mcp.config import Profile, load_profiles

PUB = Profile("test-pub", "pub", "AKAKAKAK", "SK")
ENV = ("NCLOUD_ACCESS_KEY", "NCLOUD_SECRET_KEY", "NCLOUD_ZONE", "NCP_ALLOW_WRITE",
       "NCP_WRITE_ALLOWLIST", "NCP_MCP_EXTRA_SERVICES", "NCP_MCP_AUDIT_LOG", "NCP_MCP_CONFIG")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    async def _nosleep(_):
        return None

    monkeypatch.setattr(client, "_sleep", _nosleep)
    for v in ENV:
        monkeypatch.delenv(v, raising=False)


def run(handler, profile=PUB, **kw):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await call(http, profile, **kw)

    return asyncio.run(go())


def never(req):
    raise AssertionError(f"must not send {req.url}")


def ok(req):
    return httpx.Response(200, json={})


def write_config(monkeypatch, tmp_path, text):
    cfg = tmp_path / "configure"
    cfg.write_text(text, encoding="utf-8")
    monkeypatch.setenv("NCP_MCP_CONFIG", str(cfg))
    return cfg


PROFILE = "[test-pub]\nncloud_access_key_id = AKAKAKAK\nncloud_secret_access_key = SK\nncloud_zone = pub\n"


def server_with(monkeypatch, handler):
    from ncp_mcp import server

    monkeypatch.setattr(server, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return server


# ---- A1/A5: REST segments in another case, block message ------------------------------------

@pytest.mark.parametrize("seg", [
    "restartKafkaService", "restartkafkaservice", "RestartKafkaService", "RESTARTKAFKASERVICE",
    "_restartKafkaService", "restart-kafka-service", "restart_kafka_service", ".restartKafkaService",
])
def test_rest_state_change_in_any_case_is_blocked_before_sending(seg):
    assert guard.is_read_only("GET", f"/cluster/{seg}/1", False) is False
    with pytest.raises(CallError, match="write operation"):
        run(never, service="vcdss", action=f"/cluster/{seg}/1")


@pytest.mark.parametrize("action", [
    "/cluster/getClusterInfoList", "/cluster/x/status", "/stats", "/clusters/u1/addons",
    "/clusters/u1/addon-configs", "/timeZone", "/trigger/timezone", "/import/getDataImportHistory/1",
    "/sub-accounts", "/caller-identity", "/clusters/u1/node-pool",
])
def test_rest_reads_and_plain_nouns_still_pass(action):
    assert guard.is_read_only("GET", action, False) is True


def test_shared_gateway_rule_is_unchanged():
    assert guard.is_read_only("GET", "/getServerInstanceList", True)
    for bad in ("/restartServerInstances", "/RestartServerInstances", "/getserverinstancelist"):
        assert not guard.is_read_only("GET", bad, True)


def test_rest_block_message_names_the_segment_and_rest_rule():
    with pytest.raises(CallError) as e:
        run(never, service="sourcecommit", action="/repository/myRepo")
    msg = str(e.value)
    assert "'myRepo'" in msg and "REST-style" in msg
    assert "ncp_write" in msg and "'sourcecommit:/repository/myRepo'" in msg
    with pytest.raises(CallError) as e:
        run(never, service="vcdss", action="/cluster/restartkafkaservice/1")
    assert "'restartkafkaservice'" in str(e.value) and "'restart'" in str(e.value)


def test_shared_block_message_keeps_the_gateway_rule():
    with pytest.raises(CallError) as e:
        run(never, service="vserver", action="terminateServerInstances")
    assert "single camelCase name" in str(e.value) and "camelCase name)" not in str(e.value)


# ---- A2/A4: credential reads and action syntax ------------------------------------------------

@pytest.mark.parametrize("action", [
    "/clusters/u1/kubeconfig.yaml", "/clusters/u1/kube-config", "/clusters/u1/KubeConfig",
    "/clusters/u1/kube_config.yml", "/getRoot_Password", "/clusters/u1/.kubeconfig",
])
def test_kubeconfig_variants_are_credentials(action):
    assert guard.is_sensitive(action)
    svc = "vserver" if "Root" in action else "vnks"
    with pytest.raises(CallError, match="credentials"):
        run(never, service=svc, action=action)


@pytest.mark.parametrize("action", ["/clusters/u1/kubeconfig.", "/sub-accounts/./1", "/a/.",
                                    "/x./y", "getX\n", "/a\n"])
def test_dot_segments_and_trailing_newline_are_invalid(action):
    assert not guard.valid_action(action)


def test_dot_segments_never_reach_the_network():
    for action in ("/clusters/u1/kubeconfig.", "/sub-accounts/./1"):
        with pytest.raises(CallError, match="invalid characters"):
            run(never, service="vnks", action=action)


def test_plain_dots_inside_a_segment_stay_valid():
    assert guard.valid_action("/objects/file.txt") and guard.valid_action("/v1.2/x")


# ---- A3: unknown mode -------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["admin", "", None, "READ"])
def test_unknown_mode_is_refused_before_any_guard(mode):
    with pytest.raises(CallError, match="unknown mode"):
        run(never, service="vserver", action="terminateServerInstances", mode=mode)


# ---- B1: configuration entries that are not recognized ----------------------------------------

def test_extra_services_problems_and_normalization(monkeypatch):
    monkeypatch.setenv("NCP_MCP_EXTRA_SERVICES",
                       'gov:cdn, PUB : MadeUp ,pub cdn,"fin:cdn",gov:cdn;fin:cdn,*:cdn,gov:*,xyz:cdn')
    assert "cdn" in endpoints.allowed_services("gov")
    assert "madeup" in endpoints.allowed_services("pub")  # zone and service case-blind
    assert "cdn" not in endpoints.allowed_services("fin")
    probs = endpoints.extra_services_problems()
    assert [p["entry"] for p in probs] == ["pub cdn", '"fin:cdn"', "gov:cdn;fin:cdn", "*:cdn",
                                           "gov:*", "xyz:cdn"]
    by = {p["entry"]: p["problem"] for p in probs}
    assert "quotes" in by['"fin:cdn"'] and "','" in by["gov:cdn;fin:cdn"]
    assert "wildcards are not supported" in by["*:cdn"] and "unknown zone" in by["xyz:cdn"]
    assert all(p["setting"] == "NCP_MCP_EXTRA_SERVICES" for p in probs)


def test_write_allowlist_problems_leave_matching_unchanged(monkeypatch):
    monkeypatch.setenv("NCP_WRITE_ALLOWLIST",
                       'vserver:stopServerInstances,post subaccount:/sub-accounts,vserver stopX,'
                       'subaccount:/a POST,"vserver:startX",vserver:*,vserver:a;vserver:b,'
                       'VSERVER:rebootServerInstances,FETCH vserver:x')
    assert guard.write_allowlist() == {"GET vserver:/stopServerInstances",
                                       "POST subaccount:/sub-accounts",
                                       "GET vserver:/rebootServerInstances"}
    assert [p["entry"] for p in guard.write_allowlist_problems()] == [
        "vserver stopX", "subaccount:/a POST", '"vserver:startX"', "vserver:*",
        "vserver:a;vserver:b", "FETCH vserver:x"]


def test_a_very_long_entry_is_cut(monkeypatch):
    monkeypatch.setenv("NCP_WRITE_ALLOWLIST", "x" * 500)
    (p,) = guard.write_allowlist_problems()
    assert len(p["entry"]) == guard.MAX_SHOWN + 1 and p["entry"].endswith("…")


def test_write_block_message_mentions_unrecognized_entries(monkeypatch):
    monkeypatch.setenv("NCP_ALLOW_WRITE", "true")
    monkeypatch.setenv("NCP_WRITE_ALLOWLIST", "vserver:stopServerInstances;vserver:startServerInstances")
    with pytest.raises(CallError, match="1 NCP_WRITE_ALLOWLIST entry was not recognized"):
        run(never, service="vserver", action="stopServerInstances", mode="write")
    monkeypatch.setenv("NCP_WRITE_ALLOWLIST", "vserver:rebootServerInstances")
    with pytest.raises(CallError) as e:
        run(never, service="vserver", action="stopServerInstances", mode="write")
    assert "not recognized" not in str(e.value)


def test_ncp_profiles_reports_config_warnings(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE)
    monkeypatch.setenv("NCP_MCP_EXTRA_SERVICES", "gov cdn")
    monkeypatch.setenv("NCP_WRITE_ALLOWLIST", "vserver:*")
    server = server_with(monkeypatch, never)
    out = asyncio.run(server.ncp_profiles())
    assert [(w["setting"], w["entry"]) for w in out["config_warnings"]] == [
        ("NCP_MCP_EXTRA_SERVICES", "gov cdn"), ("NCP_WRITE_ALLOWLIST", "vserver:*")]
    monkeypatch.delenv("NCP_MCP_EXTRA_SERVICES")
    monkeypatch.delenv("NCP_WRITE_ALLOWLIST")
    assert "config_warnings" not in asyncio.run(server.ncp_profiles())


# ---- B2-B6: the credentials file and profiles -------------------------------------------------

def test_missing_config_file_named_by_override_is_reported(monkeypatch, tmp_path):
    monkeypatch.setenv("NCP_MCP_CONFIG", str(tmp_path / "nope"))
    res = load_profiles()
    assert res.source is None and res.path == str(tmp_path / "nope")
    assert res.problems == [{"name": "*", "error": f"NCP_MCP_CONFIG names {tmp_path / 'nope'}, "
                                                   "which does not exist"}]


def test_config_path_that_is_a_directory_is_reported(monkeypatch, tmp_path):
    monkeypatch.setenv("NCP_MCP_CONFIG", str(tmp_path))
    res = load_profiles()
    assert res.profiles == {} and "is a directory" in res.problems[0]["error"]


def test_missing_default_file_is_not_a_problem(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    res = load_profiles()
    assert res.problems == [] and res.source is None
    assert res.path == str(tmp_path / ".ncloud" / "configure")


def test_ncp_profiles_shows_the_source(monkeypatch, tmp_path):
    cfg = write_config(monkeypatch, tmp_path, PROFILE)
    server = server_with(monkeypatch, never)
    out = asyncio.run(server.ncp_profiles())
    assert out["source"] == str(cfg) and out["profiles"][0]["name"] == "test-pub"


def test_no_profile_message_names_the_overridden_path(monkeypatch, tmp_path):
    monkeypatch.setenv("NCP_MCP_CONFIG", str(tmp_path / "mine.ini"))
    from ncp_mcp import server

    with pytest.raises(CallError) as e:
        server._pick(None)
    assert str(tmp_path / "mine.ini") in str(e.value) and "~/.ncloud" not in str(e.value)


def test_parse_error_gives_line_and_section_but_not_the_line(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE + "[b-pub]\nncloud_zone = pub\nTOPSECRETVALUE\n")
    res = load_profiles()
    (p,) = res.problems
    assert "line 7" in p["error"] and "[b-pub]" in p["error"]
    assert "TOPSECRETVALUE" not in json.dumps(res.problems)
    assert res.profiles == {}


def test_duplicate_option_error_names_the_section(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE + "ncloud_zone = gov\n")
    (p,) = load_profiles().problems
    assert "DuplicateOptionError at line 5 (section [test-pub])" in p["error"]


def test_env_profile_over_file_profile_is_reported(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE.replace("test-pub", "env-pub"))
    monkeypatch.setenv("NCLOUD_ACCESS_KEY", "ENVKEYENVKEY")
    monkeypatch.setenv("NCLOUD_SECRET_KEY", "ENVSECRET")
    monkeypatch.setenv("NCLOUD_ZONE", "pub")
    res = load_profiles()
    assert res.profiles["env-pub"].access_key == "ENVKEYENVKEY"
    (w,) = res.warnings
    assert w["entry"] == "env-pub" and "environment variables are used" in w["problem"]
    server = server_with(monkeypatch, never)
    assert asyncio.run(server.ncp_profiles())["config_warnings"] == [w]


def test_no_home_directory_keeps_env_profiles(monkeypatch):
    def no_home(cls):
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", classmethod(no_home))
    monkeypatch.setenv("NCLOUD_ACCESS_KEY", "ENVKEYENVKEY")
    monkeypatch.setenv("NCLOUD_SECRET_KEY", "ENVSECRET")
    monkeypatch.setenv("NCLOUD_ZONE", "gov")
    res = load_profiles()
    assert list(res.profiles) == ["env-gov"] and res.path is None
    assert "home directory" in res.problems[0]["error"]


def test_server_imports_without_a_home_directory(tmp_path):
    import os
    import subprocess
    import sys

    script = ("import pathlib\n"
              "def no_home(cls):\n    raise RuntimeError('no home')\n"
              "pathlib.Path.home = classmethod(no_home)\n"
              "import asyncio\nfrom ncp_mcp import server\n"
              "out = asyncio.run(server.ncp_profiles())\n"
              "print(out['disabled'][0]['error'][:40])\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NCLOUD_", "NCP_"))}
    done = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True,
                          timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert "cannot find the home directory" in done.stdout


@pytest.mark.parametrize("zone,shown", [
    ("public", "'public'"), ("x" * 40, "of 40 characters"), ("pub lic", "of 7 characters")])
def test_zone_errors_do_not_echo_long_values(zone, shown):
    msg = config.validate("a-pub", zone, "AK", "SK")
    assert f"ncloud_zone {shown} is invalid" in msg


def test_env_zone_that_is_a_secret_is_not_echoed(monkeypatch, tmp_path):
    monkeypatch.setenv("NCP_MCP_CONFIG", str(tmp_path / "none"))
    monkeypatch.setenv("NCLOUD_ACCESS_KEY", "ENVKEYENVKEY")
    monkeypatch.setenv("NCLOUD_SECRET_KEY", "ENVSECRET")
    secret = "S3cr3tS3cr3tS3cr3tS3cr3tS3cr3tS3cr3tABCD"
    monkeypatch.setenv("NCLOUD_ZONE", secret)
    res = load_profiles()
    assert secret.lower() not in json.dumps(res.problems).lower()
    assert any(p["name"] == "env" for p in res.problems)


@pytest.mark.parametrize("key,masked", [("ABCDEFGH", "ABCD…"), ("ABCDEFG", "…"), ("AB", "…")])
def test_public_view_masks_short_keys_entirely(key, masked):
    assert Profile("a-pub", "pub", key, "SK").public_view()["access_key"] == masked


@pytest.mark.parametrize("value,kind", [
    ("AKÄKAKAK", "non-ASCII"), ("AK AKAKAK", "whitespace"), ('"AKAKAKAK"', "quote"),
    ("AK\x01AKAKAK", "control character"), ("AK\u200bAKAK", "non-ASCII")])
def test_keys_with_impossible_characters_disable_the_profile(monkeypatch, tmp_path, value, kind):
    write_config(monkeypatch, tmp_path, PROFILE.replace("= AKAKAKAK", "= " + value))
    res = load_profiles()
    assert res.profiles == {}
    (p,) = res.problems
    assert kind in p["error"] and "ncloud_access_key_id" in p["error"]
    assert value not in p["error"]


def test_env_key_problem_names_the_variable(monkeypatch, tmp_path):
    monkeypatch.setenv("NCP_MCP_CONFIG", str(tmp_path / "none"))
    monkeypatch.setenv("NCLOUD_ACCESS_KEY", "ENVKEY")
    monkeypatch.setenv("NCLOUD_SECRET_KEY", "ENV SECRET")
    monkeypatch.setenv("NCLOUD_ZONE", "pub")
    res = load_profiles()
    assert any("NCLOUD_SECRET_KEY contains whitespace" in p["error"] for p in res.problems)


# ---- C1/C2: result size of error bodies, non-JSON bodies ---------------------------------------

def test_large_json_error_body_is_capped():
    big = {"error": {"errorCode": "500", "message": "x" * 300_000}}
    r = run(lambda req: httpx.Response(500, json=big), service="vserver", action="getRegionList",
            max_chars=20_000)
    assert r["status"] == 500 and len(json.dumps(r, ensure_ascii=False)) <= 20_000
    assert isinstance(r["error"], str) and r["error"].startswith('{"error"')
    reason = r["truncated"]["reason"]
    assert reason.startswith("the error body exceeded") and "error is cut JSON text" in reason
    assert "fields" not in reason  # columns cannot shrink an error body


def test_small_error_body_is_untouched():
    r = run(lambda req: httpx.Response(401, json={"error": "auth"}), service="vserver",
            action="getRegionList")
    assert r["error"] == {"error": "auth"} and "truncated" not in r


def test_long_non_json_body_is_marked_cut():
    r = run(lambda req: httpx.Response(200, text="<html>" + "x" * 5000), service="vserver",
            action="getRegionList")
    assert len(r["data"]) == client.MAX_ERROR_BODY
    assert r["truncated"]["returned"] is None and "not JSON" in r["truncated"]["reason"]


def test_short_non_json_body_is_not_marked():
    r = run(lambda req: httpx.Response(200, text="OK"), service="vserver", action="getRegionList")
    assert r["data"] == "OK" and "truncated" not in r


def test_long_non_json_error_is_marked_cut():
    r = run(lambda req: httpx.Response(502, text="y" * 5000), service="vserver",
            action="getRegionList")
    assert len(r["error"]) == client.MAX_ERROR_BODY and "not JSON" in r["truncated"]["reason"]


# ---- C3/C4/C6/C7: paging ---------------------------------------------------------------------

ITEMS = [{"serverInstanceNo": str(i)} for i in range(1, 11)]


def paged(page_fn, total=10, first=3):
    """First call (no pageNo): `first` items and totalRows=total. Pages come from page_fn."""

    def handler(req):
        q = {k: v[0] for k, v in parse_qs(urlsplit(str(req.url)).query).items()}
        if "pageNo" not in q:
            body = {"totalRows": total, "serverInstanceList": ITEMS[:first]}
        else:
            body = page_fn(int(q["pageNo"]), int(q["pageSize"]), req)
            if isinstance(body, httpx.Response):
                return body
        return httpx.Response(200, json={"getServerInstanceListResponse": body})

    return handler


def normal(no, size, req):
    chunk = ITEMS[(no - 1) * size:no * size]
    return {"totalRows": len(chunk), "serverInstanceList": chunk}


def srv_items(r):
    return r["data"]["getServerInstanceListResponse"]["serverInstanceList"]


def test_parallel_paging_keeps_order():
    r = run(paged(normal), service="vserver", action="getServerInstanceList")
    assert r["paging"] == {"auto": True, "complete": True, "pages": 4, "returned": 10, "total": 10}
    assert [i["serverInstanceNo"] for i in srv_items(r)] == [str(i) for i in range(1, 11)]


def test_ignored_page_number_is_incomplete():
    r = run(paged(lambda no, size, req: {"totalRows": 3, "serverInstanceList": ITEMS[:3]}),
            service="vserver", action="getServerInstanceList")
    assert r["paging"]["complete"] is False and "repeated page 1" in r["paging"]["reason"]
    assert r["truncated"]["returned"] == 3


def test_changed_list_key_is_incomplete():
    def page(no, size, req):
        if no == 2:
            return {"totalRows": 3, "otherList": ITEMS[3:6]}
        return normal(no, size, req)

    r = run(paged(page), service="vserver", action="getServerInstanceList")
    assert r["paging"]["complete"] is False and "'otherList'" in r["paging"]["reason"]
    assert r["paging"]["returned"] == 3


def test_more_items_than_total_is_incomplete():
    def page(no, size, req):
        return {"totalRows": 3, "serverInstanceList": [{"serverInstanceNo": f"{no}-{i}"}
                                                       for i in range(3)]}

    r = run(paged(page, total=10), service="vserver", action="getServerInstanceList")
    assert r["paging"]["complete"] is False and "more items (12)" in r["paging"]["reason"]


def test_network_error_mid_paging_keeps_earlier_pages():
    def page(no, size, req):
        if no == 3:
            raise httpx.ReadTimeout("slow", request=req)
        return normal(no, size, req)

    r = run(paged(page), service="vserver", action="getServerInstanceList")
    assert r["status"] == 200 and r["paging"]["complete"] is False
    assert r["paging"]["returned"] == 6 and "page 3 failed: timeout" in r["paging"]["reason"]


def test_http_error_mid_paging_gives_the_body():
    def page(no, size, req):
        if no == 2:
            return httpx.Response(400, json={"responseError": {"returnMessage": "bad page"}})
        return normal(no, size, req)

    r = run(paged(page), service="vserver", action="getServerInstanceList")
    assert "page 2 failed with HTTP 400" in r["paging"]["reason"] and "bad page" in r["paging"]["reason"]
    assert r["paging"]["returned"] == 3


def test_page_retried_on_429_in_parallel():
    seen = []

    def page(no, size, req):
        seen.append(no)
        if no == 2 and seen.count(2) == 1:
            return httpx.Response(429, json={})
        return normal(no, size, req)

    r = run(paged(page), service="vserver", action="getServerInstanceList")
    assert r["paging"]["complete"] is True and seen.count(2) == 2


def test_pages_run_concurrently_within_the_limit(monkeypatch):
    monkeypatch.setattr(client, "MAX_CONCURRENCY", 3)
    monkeypatch.setattr(client, "_sem", None)
    state = {"now": 0, "peak": 0}
    many = [{"serverInstanceNo": str(i)} for i in range(100)]

    async def handler(req):
        q = {k: v[0] for k, v in parse_qs(urlsplit(str(req.url)).query).items()}
        state["now"] += 1
        state["peak"] = max(state["peak"], state["now"])
        await asyncio.sleep(0.01)
        state["now"] -= 1
        if "pageNo" not in q:
            body = {"totalRows": 100, "serverInstanceList": many[:10]}
        else:
            no, size = int(q["pageNo"]), int(q["pageSize"])
            chunk = many[(no - 1) * size:no * size]
            body = {"totalRows": len(chunk), "serverInstanceList": chunk}
        return httpx.Response(200, json={"getServerInstanceListResponse": body})

    r = run(handler, service="vserver", action="getServerInstanceList")
    assert r["paging"]["complete"] is True and r["paging"]["pages"] == 10
    assert [i["serverInstanceNo"] for i in srv_items(r)] == [str(i) for i in range(100)]
    assert state["peak"] == 3


def test_page_limit_still_applies(monkeypatch):
    monkeypatch.setattr(client, "MAX_PAGES", 2)
    r = run(paged(normal), service="vserver", action="getServerInstanceList")
    assert r["paging"]["pages"] == 2 and r["paging"]["returned"] == 6
    assert r["paging"]["reason"] == "stopped at the 2-page limit"


def test_rest_paging_network_error_and_shape():
    def handler(req):
        q = {k: v[0] for k, v in parse_qs(urlsplit(str(req.url)).query).items()}
        page = int(q.get("page", 0))
        if page == 1:
            return httpx.Response(200, json={"unexpected": True})
        return httpx.Response(200, json={"page": 0, "items": [1, 2], "hasNext": True})

    r = run(handler, service="subaccount", action="/sub-accounts")
    assert r["paging"]["complete"] is False and r["paging"]["returned"] == 2
    assert "HTTP 200" not in r["paging"]["reason"] and "has no 'items'" in r["paging"]["reason"]

    def broken(req):
        if "page=" in str(req.url):
            raise httpx.ConnectError("down", request=req)
        return httpx.Response(200, json={"page": 0, "items": [1, 2], "hasNext": True})

    r = run(broken, service="subaccount", action="/sub-accounts")
    assert r["paging"]["returned"] == 2 and "page 1 failed: network error" in r["paging"]["reason"]


@pytest.mark.parametrize("total,complete,auto", [("10", True, True), (" 10", True, True)])
def test_total_rows_as_a_numeric_string(total, complete, auto):
    r = run(paged(normal, total=total), service="vserver", action="getServerInstanceList")
    assert r["paging"]["complete"] is complete and r["paging"]["auto"] is auto
    assert r["paging"]["total"] == 10


@pytest.mark.parametrize("total", [True, "abc", -1, 2.5, None])
def test_total_rows_that_is_not_a_count(total):
    r = run(paged(never, total=total), service="vserver", action="getServerInstanceList")
    assert r["paging"]["complete"] is None and "totalRows is not a count" in r["paging"]["reason"]
    assert "truncated" not in r


@pytest.mark.parametrize("value", [None, ""])
def test_empty_page_number_counts_as_not_given(value):
    seen = []

    def handler(req):
        seen.append(str(req.url))
        return paged(normal)(req)

    r = run(handler, service="vserver", action="getServerInstanceList",
            params={"pageNo": value, "pageSize": value})
    assert r["paging"]["auto"] is True and r["paging"]["complete"] is True
    assert "pageNo" not in seen[0]


def test_generic_total_as_numeric_string():
    r = run(lambda req: httpx.Response(200, json={"contents": [1, 2], "totalElements": "5"}),
            service="vserver", action="getRegionList")
    assert r["paging"]["complete"] is False and r["paging"]["total"] == 5


# ---- C5/C8: writes that break after sending, Retry-After ---------------------------------------

@pytest.mark.parametrize("exc,applied", [
    (httpx.ReadError, True), (httpx.RemoteProtocolError, True), (httpx.WriteError, True),
    (httpx.ConnectError, False), (httpx.ProxyError, False)])
def test_write_connection_errors(monkeypatch, exc, applied):
    monkeypatch.setenv("NCP_ALLOW_WRITE", "true")
    monkeypatch.setenv("NCP_WRITE_ALLOWLIST", "vserver:stopServerInstances")
    n = []

    def handler(req):
        n.append(1)
        raise exc("broken", request=req)

    with pytest.raises(client.SendError) as e:
        run(handler, service="vserver", action="stopServerInstances", mode="write")
    assert len(n) == 1
    assert ("may or may not have been applied" in str(e.value)) is applied
    assert e.value.maybe_applied is applied


@pytest.mark.parametrize("value", ["²", "1.5", "-3", "", "Wed, 21 Oct 2026 07:28:00 GMT", "3"])
def test_retry_after_never_raises(value):
    # Header bytes are read as latin-1, so the byte 0xB2 arrives as "²" (isdigit() is true).
    resp = httpx.Response(429, headers=[(b"Retry-After", value.encode("latin-1"))])
    assert 0 <= client._retry_after(resp, 1) <= client.MAX_BACKOFF


def test_retry_after_superscript_through_a_call():
    n = []

    def handler(req):
        n.append(1)
        if len(n) == 1:
            return httpx.Response(429, headers=[(b"Retry-After", "²".encode("latin-1"))], json={})
        return httpx.Response(200, json={})

    assert run(handler, service="vserver", action="getRegionList")["status"] == 200


# ---- C9-C12: server layer ---------------------------------------------------------------------

def socks_missing():
    raise ImportError("Using SOCKS proxy, but the 'socksio' package is not installed.")


def test_ncp_read_reports_a_client_that_cannot_be_created(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE)
    from ncp_mcp import server

    monkeypatch.setattr(server, "_http", socks_missing)
    out = asyncio.run(server.ncp_read([{"service": "vserver", "action": "getRegionList"}]))
    assert "cannot create the HTTP client" in out["error"] and "socksio" in out["error"]


def test_client_error_hides_other_messages():
    from ncp_mcp import server

    msg = server._client_error(ValueError("bad proxy http://user:pw@proxy"))
    assert "pw" not in msg and "ValueError" in msg


def test_verify_reports_a_client_that_cannot_be_created(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE)
    from ncp_mcp import server

    monkeypatch.setattr(server, "_http", socks_missing)
    out = asyncio.run(server.ncp_profiles(verify=True))
    assert "socksio" in out["profiles"][0]["identity"]["error"]


def test_ncp_write_reports_a_client_that_cannot_be_created(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE)
    monkeypatch.setenv("NCP_ALLOW_WRITE", "true")
    from ncp_mcp import server

    monkeypatch.setattr(server, "_http", socks_missing)
    out = asyncio.run(server.ncp_write("vserver", "stopServerInstances"))
    assert "socksio" in out["error"]


def test_ncp_profiles_survives_a_failing_loader(monkeypatch):
    from ncp_mcp import server

    def boom():
        raise RuntimeError("x")

    monkeypatch.setattr(server, "load_profiles", boom)
    assert asyncio.run(server.ncp_profiles()) == {
        "error": "internal error (RuntimeError); the request was not completed"}


@pytest.mark.parametrize("response,expect", [
    (httpx.Response(200, text="<html>login</html>"), "not JSON"),
    (httpx.Response(200, content=b""), "empty body"),
    (httpx.Response(200, json=[1, 2]), "JSON list"),
    (httpx.Response(200, json={"foo": 1}), "without 'id'"),
])
def test_verify_rejects_odd_success_bodies(monkeypatch, tmp_path, response, expect):
    write_config(monkeypatch, tmp_path, PROFILE)
    server = server_with(monkeypatch, lambda req: response)
    ident = asyncio.run(server.ncp_profiles(verify=True))["profiles"][0]["identity"]
    assert expect in ident["error"] and "could not be confirmed" in ident["error"]


def test_verify_success_and_zones_without_sts(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE
                 + PROFILE.replace("test-pub", "test-gov").replace("= pub", "= gov")
                 + PROFILE.replace("test-pub", "test-fin").replace("= pub", "= fin"))
    sent = []

    def handler(req):
        sent.append(f"{req.url.host}{req.url.path}")
        return httpx.Response(200, json={"id": "123", "loginAlias": "me", "userType": "Sub"})

    server = server_with(monkeypatch, handler)
    out = asyncio.run(server.ncp_profiles(verify=True))
    by = {p["name"]: p["identity"] for p in out["profiles"]}
    ok = {"id": "123", "loginAlias": "me", "userType": "Sub"}
    assert by == {"test-pub": ok, "test-gov": ok, "test-fin": ok}   # #22, fin STS
    assert sorted(sent) == ["sts.apigw.fin-ntruss.com/api/v1/caller-identity",
                            "sts.apigw.gov-ntruss.com/api/v1/caller-identity",
                            "sts.apigw.ntruss.com/api/v1/caller-identity"]


def test_verify_on_a_zone_without_sts(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE)
    real = endpoints.allowed_services
    monkeypatch.setattr(endpoints, "allowed_services",
                        lambda zone: [s for s in real(zone) if s != "sts"])
    server = server_with(monkeypatch, never)
    ident = asyncio.run(server.ncp_profiles(verify=True))["profiles"][0]["identity"]
    assert ident == {"error": "verify not available in this zone (pub): NCP STS "
                              "is not on this zone's service list"}


@pytest.mark.parametrize("bad", ["", "  ", 0, [], {}, False])
def test_call_item_profile_must_be_a_name(monkeypatch, tmp_path, bad):
    write_config(monkeypatch, tmp_path, PROFILE)
    server = server_with(monkeypatch, never)
    out = asyncio.run(server.ncp_read([{"service": "vserver", "action": "getRegionList",
                                        "profile": bad}]))
    assert "profile must be a non-empty string" in out["results"][0]["error"]


def test_call_item_profile_null_uses_the_top_level(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE)
    server = server_with(monkeypatch, ok)
    out = asyncio.run(server.ncp_read([{"service": "vserver", "action": "getRegionList",
                                        "profile": None}], profile="test-pub"))
    assert out["failed"] == 0


def test_ncp_write_empty_profile_is_refused(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE)
    monkeypatch.setenv("NCP_ALLOW_WRITE", "true")
    server = server_with(monkeypatch, never)
    out = asyncio.run(server.ncp_write("vserver", "stopServerInstances", profile=""))
    assert "profile must be a non-empty string" in out["error"]


# ---- D1: one shared client for reads, a new one per write -------------------------------------

def counting_factory(handler, made):
    def factory():
        c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        made.append(c)
        return c

    return factory


def test_reads_share_one_client_while_the_server_runs(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE)
    monkeypatch.setenv("NCP_ALLOW_WRITE", "true")
    monkeypatch.setenv("NCP_WRITE_ALLOWLIST", "vserver:stopServerInstances")
    from ncp_mcp import server

    made = []
    monkeypatch.setattr(server, "_http", counting_factory(ok, made))

    async def go():
        async with server._lifespan(server.mcp):
            for _ in range(3):
                assert (await server.ncp_read([{"service": "vserver", "action": "getRegionList"}]))["failed"] == 0
            await server.ncp_profiles(verify=True)
            assert len(made) == 1 and not made[0].is_closed
            for _ in range(2):
                assert (await server.ncp_write("vserver", "stopServerInstances"))["status"] == 200
            assert len(made) == 3 and made[1].is_closed and made[2].is_closed
            assert not made[0].is_closed
        assert made[0].is_closed and server._shared is None

    asyncio.run(go())


def test_mcp_client_session_enters_the_lifespan(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE)
    from mcp import Client

    from ncp_mcp import server

    made = []
    monkeypatch.setattr(server, "_http", counting_factory(ok, made))

    async def go():
        async with Client(server.mcp) as c:
            for _ in range(3):
                r = await c.call_tool("ncp_read", {"calls": [
                    {"service": "vserver", "action": "getRegionList"}]})
                assert not r.is_error
        return len(made)

    assert asyncio.run(go()) == 1
    assert made[0].is_closed


def test_without_the_lifespan_each_read_gets_its_own_client(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE)
    from ncp_mcp import server

    made = []
    monkeypatch.setattr(server, "_http", counting_factory(ok, made))
    for _ in range(2):
        asyncio.run(server.ncp_read([{"service": "vserver", "action": "getRegionList"}]))
    assert len(made) == 2 and all(c.is_closed for c in made)


def test_lifespan_survives_a_client_that_cannot_be_created(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE)
    from ncp_mcp import server

    monkeypatch.setattr(server, "_http", socks_missing)

    async def go():
        async with server._lifespan(server.mcp):
            return await server.ncp_read([{"service": "vserver", "action": "getRegionList"}])

    assert "socksio" in asyncio.run(go())["error"]


# ---- E: write audit log -----------------------------------------------------------------------

def _audit_setup(monkeypatch, tmp_path, allow="POST subaccount:/sub-accounts"):
    write_config(monkeypatch, tmp_path, PROFILE)
    monkeypatch.setenv("NCP_ALLOW_WRITE", "true")
    monkeypatch.setenv("NCP_WRITE_ALLOWLIST", allow)
    log = tmp_path / "audit.jsonl"
    monkeypatch.setenv("NCP_MCP_AUDIT_LOG", str(log))
    return log


def lines(log):
    return [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]


def test_audit_records_keys_never_values(monkeypatch, tmp_path):
    log = _audit_setup(monkeypatch, tmp_path)
    server = server_with(monkeypatch, lambda req: httpx.Response(
        201, json={"requestId": "req-42", "subAccountId": "x"}))
    out = asyncio.run(server.ncp_write(
        "subaccount", "/sub-accounts", "POST", params={"regionCode": "KR"},
        body={"loginId": "alice", "password": "Hunter2!Secret", "nested": {"token": "T0KEN"}}))
    assert out["status"] == 201 and "audit_warning" not in out
    (rec,) = lines(log)
    assert rec["profile"] == "test-pub" and rec["zone"] == "pub" and rec["method"] == "POST"
    assert rec["target"] == "subaccount.apigw.ntruss.com/api/v1/sub-accounts"
    assert rec["param_keys"] == ["regionCode"] and rec["body_keys"] == ["loginId", "nested", "password"]
    assert rec["status"] == 201 and rec["request_id"] == "req-42" and rec["result"] == "ok"
    assert rec["time"].endswith("Z")
    text = log.read_text(encoding="utf-8")
    for value in ("alice", "Hunter2!Secret", "T0KEN", "KR", "AKAKAKAK"):
        assert value not in text


def test_audit_finds_the_shared_gateway_request_id(monkeypatch, tmp_path):
    log = _audit_setup(monkeypatch, tmp_path, "vserver:stopServerInstances")
    server = server_with(monkeypatch, lambda req: httpx.Response(200, json={
        "stopServerInstancesResponse": {"requestId": "abc", "returnCode": "0"}}))
    asyncio.run(server.ncp_write("vserver", "stopServerInstances",
                                 params={"serverInstanceNoList": ["1", "2"]}))
    (rec,) = lines(log)
    assert rec["request_id"] == "abc" and rec["param_keys"] == ["serverInstanceNoList"]
    assert rec["target"] == "ncloud.apigw.ntruss.com/vserver/v2/stopServerInstances"


@pytest.mark.parametrize("handler,result,status", [
    (lambda req: httpx.Response(400, json={"error": "bad"}), "error", 400),
    (lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("slow", request=req)), "unknown", None),
    (lambda req: (_ for _ in ()).throw(httpx.RemoteProtocolError("gone", request=req)), "unknown", None),
    (lambda req: (_ for _ in ()).throw(httpx.ConnectError("down", request=req)), "error", None),
])
def test_audit_results(monkeypatch, tmp_path, handler, result, status):
    log = _audit_setup(monkeypatch, tmp_path)
    server = server_with(monkeypatch, handler)
    asyncio.run(server.ncp_write("subaccount", "/sub-accounts", "POST", body={"loginId": "a"}))
    (rec,) = lines(log)
    assert rec["result"] == result and rec["status"] == status
    assert rec["target"] == "subaccount.apigw.ntruss.com/api/v1/sub-accounts"


def test_audit_records_rejected_writes(monkeypatch, tmp_path):
    log = _audit_setup(monkeypatch, tmp_path)
    server = server_with(monkeypatch, never)
    out = asyncio.run(server.ncp_write("subaccount", "/sub-accounts/1", "DELETE",
                                       body={"password": "p"}))
    assert "NCP_WRITE_ALLOWLIST" in out["error"]
    asyncio.run(server.ncp_write("vserver", "stopServerInstances", profile="nope-pub"))
    a, b = lines(log)
    assert a["result"] == "rejected" and a["status"] is None and a["body_keys"] == ["password"]
    assert a["target"] == "subaccount:/sub-accounts/1" and a["profile"] == "test-pub"
    assert b["result"] == "rejected" and b["profile"] == "nope-pub" and b["zone"] is None


@pytest.mark.parametrize("status,result", [(502, "unknown"), (504, "unknown"), (500, "error"),
                                           (503, "error")])
def test_write_gateway_errors_may_have_been_applied(monkeypatch, tmp_path, status, result):
    log = _audit_setup(monkeypatch, tmp_path)
    server = server_with(monkeypatch, lambda req: httpx.Response(status, text="gateway"))
    out = asyncio.run(server.ncp_write("subaccount", "/sub-accounts", "POST", body={}))
    assert out["status"] == status
    assert ("may or may not have been applied" in out.get("warning", "")) == (result == "unknown")
    (rec,) = lines(log)
    assert rec["result"] == result and rec["status"] == status


def test_write_internal_error_after_sending_is_unknown(monkeypatch, tmp_path, caplog):
    from ncp_mcp import client

    log = _audit_setup(monkeypatch, tmp_path)
    server = server_with(monkeypatch, lambda req: httpx.Response(201, json={"ok": True}))

    def boom(*a, **k):
        raise KeyError("Hunter2!Secret")

    monkeypatch.setattr(client, "cap_result", boom)  # fails after NCP answered
    out = asyncio.run(server.ncp_write("subaccount", "/sub-accounts", "POST",
                                       body={"password": "Hunter2!Secret"}))
    assert out["error"].startswith("internal error (KeyError)")
    assert "may or may not have been applied" in out["error"]
    (rec,) = lines(log)
    assert rec["result"] == "unknown"
    # stderr names where it failed, never the exception's text (it can hold request values)
    logged = caplog.text
    assert "KeyError" in logged and "client.py" in logged and "Hunter2" not in logged


def test_cancelled_write_is_still_audited(monkeypatch, tmp_path):
    log = _audit_setup(monkeypatch, tmp_path)
    started = asyncio.Event()

    async def slow(req):
        started.set()
        await asyncio.sleep(3600)

    server = server_with(monkeypatch, slow)

    async def go():
        task = asyncio.create_task(server.ncp_write("subaccount", "/sub-accounts", "POST", body={}))
        await started.wait()  # the request is in flight
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    (rec,) = lines(log)
    assert rec["result"] == "unknown" and rec["status"] is None and rec["profile"] == "test-pub"


def test_audit_lines_end_with_lf(monkeypatch, tmp_path):
    log = _audit_setup(monkeypatch, tmp_path)
    server = server_with(monkeypatch, lambda req: httpx.Response(201, json={}))
    asyncio.run(server.ncp_write("subaccount", "/sub-accounts", "POST", body={}))
    raw = log.read_bytes()
    assert raw.endswith(b"}\n") and b"\r" not in raw


def test_audit_failure_only_warns(monkeypatch, tmp_path):
    _audit_setup(monkeypatch, tmp_path)
    monkeypatch.setenv("NCP_MCP_AUDIT_LOG", str(tmp_path))  # a directory: cannot append
    server = server_with(monkeypatch, lambda req: httpx.Response(201, json={"ok": True}))
    out = asyncio.run(server.ncp_write("subaccount", "/sub-accounts", "POST", body={}))
    assert out["status"] == 201 and out["data"] == {"ok": True}
    assert "audit log not written" in out["audit_warning"]


def test_audit_is_off_by_default(monkeypatch, tmp_path):
    _audit_setup(monkeypatch, tmp_path)
    monkeypatch.delenv("NCP_MCP_AUDIT_LOG")
    server = server_with(monkeypatch, lambda req: httpx.Response(201, json={}))
    out = asyncio.run(server.ncp_write("subaccount", "/sub-accounts", "POST", body={}))
    assert "audit_warning" not in out
    assert not (tmp_path / "audit.jsonl").exists()


def test_reads_are_not_audited(monkeypatch, tmp_path):
    log = _audit_setup(monkeypatch, tmp_path)
    server = server_with(monkeypatch, ok)
    asyncio.run(server.ncp_read([{"service": "vserver", "action": "getRegionList"}]))
    assert not log.exists()


# ---- D3: docs index built in the background once the server runs ------------------------------

def test_lifespan_builds_the_docs_index(monkeypatch, tmp_path):
    write_config(monkeypatch, tmp_path, PROFILE)
    from ncp_mcp import docs, server

    monkeypatch.setattr(server, "_http", counting_factory(ok, []))
    docs._docs.cache_clear()

    async def go():
        async with server._lifespan(server.mcp):
            pass

    asyncio.run(go())  # leaving the lifespan waits for the build
    assert docs._docs.cache_info().currsize == 1


def test_docs_warm_up_ignores_a_damaged_spec(monkeypatch, tmp_path):
    from ncp_mcp import docs, server

    bad = tmp_path / "ncp_docs.json"
    bad.write_text("{", encoding="utf-8")
    monkeypatch.setattr(docs, "SPEC", bad)
    docs._docs.cache_clear()
    try:
        server._warm_docs()  # no exception
        assert "cannot read the packaged docs spec" in asyncio.run(server.ncp_search_docs("x"))["error"]
    finally:
        docs._docs.cache_clear()
