"""ncp_search_docs / ncp_get_doc over a small fake spec, and over the packaged one."""

import asyncio
import json

import pytest

from ncp_mcp import docs, endpoints, server


def _doc(zone, service, action, method, title, params=(), slug="x"):
    return {"zone": zone, "service": service, "action": action, "method": list(method),
            "slug": slug or title, "title": title, "params": list(params)}


FAKE = (
    _doc("pub", "vserver", "/getServerInstanceList", ["GET", "POST"], "getServerInstanceList", [
        {"name": "regionCode", "type": "String", "required": "optional", "in": "query"},
        {"name": "pageSize", "type": "Integer", "required": "conditional", "in": "query", "default": "1"},
        {"name": "sortingOrder", "type": "String", "required": "optional", "in": "query",
         "values": ["ASC", "DESC"], "default": "ASC"},
    ], slug="compute-vserver-server-getserverinstancelist"),
    _doc("gov", "vserver", "/getServerInstanceList", ["GET", "POST"], "getServerInstanceList", [
        {"name": "regionCode", "type": "String", "required": "optional", "in": "query"},
        {"name": "pageSize", "type": "Integer", "required": "conditional", "in": "query", "default": "1"},
        {"name": "sortingOrder", "type": "String", "required": "optional", "in": "query",
         "values": ["ASC", "DESC"], "default": "ASC"},
    ], slug="compute-vserver-server-getserverinstancelist"),
    _doc("pub", "vserver", "/stopServerInstances", ["GET", "POST"], "stopServerInstances"),
    _doc("pub", "vserver", "/getRootPassword", ["GET", "POST"], "getRootPassword"),
    _doc("pub", "vloadbalancer", "/getLoadBalancerListenerList", ["GET", "POST"],
         "getLoadBalancerListenerList"),
    _doc("pub", "subaccount", "/sub-accounts/{subAccountId}", ["DELETE"], "deleteSubAccount", [
        {"name": "subAccountId", "type": "String", "required": "required", "in": "path"},
    ]),
    _doc("pub", "subaccount", "/sub-accounts", ["GET"], "서브 계정 목록 조회"),
)


_REAL_DOCS = docs._docs  # the loader itself; fake_spec replaces it in most tests


@pytest.fixture(autouse=True)
def fake_spec(monkeypatch):
    monkeypatch.setattr(docs, "_docs", lambda: FAKE)


def test_exact_action_name_ranks_first_and_zones_are_merged():
    out = docs.search("getserverinstancelist")
    first = out["results"][0]
    assert (first["service"], first["action"]) == ("vserver", "/getServerInstanceList")
    assert first["zones"] == ["gov", "pub"]
    assert first["method"] == "GET|POST"


def test_words_match_camel_case_parts_and_service_filter():
    out = docs.search("load balancer listener")
    assert [r["service"] for r in out["results"]] == ["vloadbalancer"]
    assert docs.search("server instance", service="vloadbalancer")["count"] == 0


def test_korean_title_and_zone_filter():
    assert docs.search("서브 계정")["results"][0]["action"] == "/sub-accounts"
    assert docs.search("server", zone="gov")["results"][0]["zones"] == ["gov"]


def test_search_caps_results(monkeypatch):
    many = tuple(_doc("pub", "vpc", f"/getThing{i}List", ["GET"], f"getThing{i}List") for i in range(30))
    monkeypatch.setattr(docs, "_docs", lambda: many)
    out = docs.search("thing")
    assert out["count"] == docs.MAX_RESULTS
    assert "30 matches" in out["note"]


@pytest.mark.parametrize("query", ["", "   ", "!!!"])
def test_search_rejects_empty_query(query):
    with pytest.raises(docs.DocsError):
        docs.search(query)


def test_get_doc_lists_params_in_one_line_each():
    out = docs.get("vserver", "getServerInstanceList")
    assert len(out["docs"]) == 1                       # pub and gov text is identical
    d = out["docs"][0]
    assert d["zones"] == ["gov", "pub"]
    assert set(d["guide"]) == {"pub", "gov"}
    assert d["guide"]["gov"].startswith("https://api-gov.ncloud-docs.com/docs/")
    lines = d["text"].splitlines()
    assert lines[1] == "GET|POST /vserver/v2/getServerInstanceList"
    assert lines[2] == "call: ncp_read service=vserver action=/getServerInstanceList"
    assert "regionCode String" in lines
    assert "pageSize? Integer =1" in lines
    assert "sortingOrder String in [ASC|DESC] =ASC" in lines


def test_get_doc_names_the_right_tool():
    assert "call: ncp_write service=vserver" in docs.get("vserver", "/stopServerInstances")["docs"][0]["text"]
    text = docs.get("vserver", "getRootPassword")["docs"][0]["text"]
    assert "ncp_write only (returns credentials)" in text
    rest = docs.get("subaccount", "/sub-accounts/123abc".replace("123abc", "{id}"))["docs"][0]["text"]
    assert "call: ncp_write method=DELETE service=subaccount" in rest
    assert "subAccountId* String @path" in rest
    assert "call: ncp_read" in docs.get("subaccount", "/sub-accounts")["docs"][0]["text"]


def test_get_doc_errors():
    with pytest.raises(docs.DocsError, match="ncp_search_docs"):
        docs.get("vserver", "noSuchAction")
    with pytest.raises(docs.DocsError, match="unknown zone"):
        docs.get("vserver", "getServerInstanceList", zone="xyz")


def test_tools_return_errors_instead_of_raising():
    assert "error" in asyncio.run(server.ncp_get_doc("vserver", "noSuchAction"))
    assert "error" in asyncio.run(server.ncp_search_docs(""))
    assert asyncio.run(server.ncp_search_docs("stop server"))["results"][0]["action"] == "/stopServerInstances"


def test_docs_tools_are_read_only_and_offline():
    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    for name in ("ncp_search_docs", "ncp_get_doc"):
        a = tools[name].annotations
        assert a.read_only_hint is True and a.open_world_hint is False


# ---- the packaged spec ------------------------------------------------------------

def test_packaged_spec_answers_a_real_lookup(monkeypatch):
    monkeypatch.undo()
    if not docs.SPEC.exists():
        pytest.skip("docs spec not generated (scripts/make_docs_spec.py)")
    docs._docs.cache_clear()
    top = docs.search("getServerInstanceList", service="vserver")["results"][0]
    assert top["action"] == "/getServerInstanceList"
    text = docs.get("vserver", "getServerInstanceList")["docs"][0]["text"]
    assert "regionCode" in text and "call: ncp_read" in text
    # Every spec row can be shown, and a documented non-GET REST method never gets "ncp_read".
    for d in docs._docs():
        shown = docs.get(d["service"], d["action"], d["zone"])["docs"]
        assert shown
        if d["method"] and set(d["method"]) != {"GET"} and not endpoints.is_shared(d["zone"], d["service"]):
            hint = docs._tool_hint(d)
            assert hint.startswith("ncp_write"), (d["service"], d["action"], d["method"], hint)


# ---- Korean words, word-level ranking, concrete paths, undocumented services ----------

RANKED = FAKE + (
    _doc("pub", "vserver", "/getInstanceTagList", ["GET", "POST"], "getInstanceTagList"),
    _doc("pub", "vserver", "/getServerImageList", ["GET", "POST"], "getServerImageList"),
    _doc("pub", "vloadbalancer", "/createLoadBalancerInstance", ["GET", "POST"],
         "createLoadBalancerInstance"),
    _doc("pub", "subaccount", "/roles", ["GET"], "역할 목록 조회"),
    _doc("pub", "subaccount", "/groups", ["POST"], "그룹 생성"),
    _doc("pub", "vcache", "/getCloudCacheInstanceList", ["GET", "POST"], "getCloudCacheInstanceList"),
    _doc("pub", "vnks", "/clusters/{uuid}", ["GET"], "Cluster 조회"),
    _doc("pub", "vnks", "/clusters/reset", ["GET"], "literal"),
    _doc("pub", "vnks", "/clusters/{uuid}/kubeconfig", ["GET"], "Kubeconfig 조회"),
    _doc("pub", "vnks", "/clusters/{uuid}/kubeconfig/reset", ["PATCH"], "Kubeconfig 재설정"),
)


def _top(query, n=1, **kw):
    return [(r["service"], r["action"]) for r in docs.search(query, **kw)["results"][:n]]


@pytest.mark.parametrize("query, want", [
    ("서버 인스턴스 목록", ("vserver", "/getServerInstanceList")),
    ("서버인스턴스목록을", ("vserver", "/getServerInstanceList")),
    ("서버 정지", ("vserver", "/stopServerInstances")),
    ("로드밸런서 생성", ("vloadbalancer", "/createLoadBalancerInstance")),
    ("서브 계정 목록", ("subaccount", "/sub-accounts")),
    ("캐시", ("vcache", "/getCloudCacheInstanceList")),
    ("valkey", ("vcache", "/getCloudCacheInstanceList")),
])
def test_korean_and_alias_queries_reach_english_action_names(monkeypatch, query, want):
    monkeypatch.setattr(docs, "_docs", lambda: RANKED)
    assert _top(query) == [want]


def test_words_match_whole_words_and_action_hits_outrank_service_hits(monkeypatch):
    monkeypatch.setattr(docs, "_docs", lambda: RANKED)
    # Whole words only: 'lis' no longer hits 'list'/'listener'.
    assert docs.search("lis")["count"] == 0
    assert _top("server instance list") == [("vserver", "/getServerInstanceList")]
    # every subaccount op has 'sub account' in its service name; the one naming it wins.
    assert _top("sub account list") == [("subaccount", "/sub-accounts")]
    assert _top("stop server") == [("vserver", "/stopServerInstances")]
    # English words also reach Korean titles (목록 조회 -> list/get).
    assert ("subaccount", "/roles") in _top("list", 10, service="subaccount")


def test_korean_particles_and_unknown_words():
    assert docs._ko_split("서버인스턴스목록을") == ["서버", "인스턴스", "목록"]
    assert docs._ko_split("역할을") == ["역할"]
    assert docs._ko_split("시나리오를") == ["시나리오"]


def test_get_matches_a_concrete_path_and_prefers_literal(monkeypatch):
    monkeypatch.setattr(docs, "_docs", lambda: RANKED)
    text = docs.get("vnks", "/clusters/abc-123/kubeconfig")["docs"][0]["text"]
    assert text.startswith("Kubeconfig 조회")
    assert docs.get("vnks", "clusters/abc/kubeconfig/reset")["docs"][0]["text"].startswith("Kubeconfig 재설정")
    assert docs.get("vnks", "/clusters/reset")["docs"][0]["text"].startswith("literal")
    assert docs.get("vnks", "/clusters/other")["docs"][0]["text"].startswith("Cluster 조회")
    assert docs.get("vnks", "/clusters/{x}")["docs"][0]["text"].startswith("Cluster 조회")
    with pytest.raises(docs.DocsError):
        docs.get("vnks", "/clusters/abc/nope")
    with pytest.raises(docs.DocsError):
        docs.get("vnks", "/clusters//kubeconfig")


@pytest.mark.parametrize("service", ["clouddb", "vses"])
def test_allowed_but_undocumented_service_says_so(service):
    with pytest.raises(docs.DocsError, match="allowed .*do not document"):
        docs.get(service, "getAnything")
    out = docs.search("list", service=service)
    assert out["count"] == 0 and "official Ncloud SDK" in out["note"]
    with pytest.raises(docs.DocsError, match="ncp_search_docs"):
        docs.get("nosuchservice", "x")


def test_hint_for_failed_calls():
    assert docs.hint("pub", "vserver", "getServerInstanceList") == (
        "the guide documents this action: ncp_get_doc service=vserver "
        "action=getServerInstanceList zone=pub shows its required parameters")
    assert docs.hint("pub", "vserver", "/getServerInstance").startswith(
        "no guide operation '/getServerInstance' for vserver in pub. "
        "Similar: GET|POST /getServerInstanceList, ")
    assert "official Ncloud SDK" in docs.hint("pub", "clouddb", "getAnything")
    assert docs.hint("pub", "nosuchservice", "getAnything") is None


def test_unsplittable_params_render_one_line(monkeypatch):
    d = _doc("fin", "vredis", "/getCloudRedisTargetVpcList", ["GET", "POST"], "getCloudRedisTargetVpcList")
    d["params"] = None
    monkeypatch.setattr(docs, "_docs", lambda: (d,))
    text = docs.get("vredis", "getCloudRedisTargetVpcList")["docs"][0]["text"]
    assert text.splitlines()[-1].startswith("(not separable")
    assert docs.search("redis target vpc")["count"] == 1


def test_packaged_spec_korean_and_concrete_paths(monkeypatch):
    monkeypatch.undo()
    if not docs.SPEC.exists():
        pytest.skip("docs spec not generated (scripts/make_docs_spec.py)")
    docs._docs.cache_clear()
    assert ("vserver", "/getServerInstanceList") in _top("서버 인스턴스 목록", 3, zone="pub")
    assert ("vserver", "/stopServerInstances") in _top("서버 정지", 3)
    assert ("vloadbalancer", "/createLoadBalancerInstance") in _top("로드밸런서 생성", 3)
    assert ("subaccount", "/sub-accounts") in _top("sub account", 3)
    assert {s for s, _a in _top("캐시", 3)} <= {"vcache", "vredis"}
    text = docs.get("vnks", "/clusters/abc/kubeconfig")["docs"][0]["text"]
    assert "/clusters/{uuid}/kubeconfig" in text


def test_operation_without_a_method_shows_the_gateway_methods(monkeypatch):
    op = {"zone": "pub", "service": "autoscaling", "action": "/createAutoScalingGroup",
          "method": [], "slug": "s", "title": "createAutoScalingGroup", "params": []}
    monkeypatch.setattr(docs, "_docs", lambda: (op,))
    text = docs.get("autoscaling", "createAutoScalingGroup", "pub")["docs"][0]["text"]
    assert "GET|POST (method not stated in the guide" in text.splitlines()[1]


def test_gov_classic_server_points_to_the_public_guide(monkeypatch):
    op = {"zone": "pub", "service": "server", "action": "/getAccessControlGroupList",
          "method": ["GET", "POST"], "slug": "s", "title": "getAccessControlGroupList", "params": []}
    monkeypatch.setattr(docs, "_docs", lambda: (op,))
    with pytest.raises(docs.DocsError, match="zone='pub'"):
        docs.get("server", "getAccessControlGroupList", "gov")


# ---- 0.8.3: damaged spec, query length, tokens, ranking on the packaged spec -------------

@pytest.fixture
def spec_file(monkeypatch, tmp_path):
    """Point the real loader at a file the test writes."""
    path = tmp_path / "ncp_docs.json"
    monkeypatch.setattr(docs, "_docs", _REAL_DOCS)
    monkeypatch.setattr(docs, "SPEC", path)
    _REAL_DOCS.cache_clear()
    yield path
    _REAL_DOCS.cache_clear()


ROW = {"zone": "pub", "service": "vserver", "action": "/getServerInstanceList",
       "method": ["GET"], "slug": "s", "title": "getServerInstanceList", "params": []}


@pytest.mark.parametrize("content, reason", [
    (b"", "not valid JSON"),
    (b'{"format": 1, "docs": [', "not valid JSON"),
    (b"\xff\xfe{}", "not UTF-8"),
    (b'{"format": 1}', "no 'docs' list"),
    (b"[]", "no 'docs' list"),
    (b'{"docs": [1]}', "docs[0] is not an object"),
    (json.dumps({"docs": [{k: v for k, v in ROW.items() if k != "title"}]}).encode(), "docs[0] has no valid 'title'"),
    (json.dumps({"docs": [dict(ROW, method="GET")]}).encode(), "docs[0] has no valid 'method'"),
    (json.dumps({"docs": [dict(ROW, params=["x"])]}).encode(), "docs[0] has invalid 'params'"),
])
def test_damaged_spec_says_it_cannot_be_read(spec_file, content, reason):
    spec_file.write_bytes(content)
    with pytest.raises(docs.DocsError, match="cannot read the packaged docs spec") as err:
        docs.search("server")
    assert reason in str(err.value)
    for out in (asyncio.run(server.ncp_search_docs("server")),
                asyncio.run(server.ncp_get_doc("vserver", "getServerInstanceList"))):
        assert out["error"].startswith("cannot read the packaged docs spec: ")
    assert docs.hint("pub", "vserver", "getServerInstanceList") is None


def test_missing_spec_says_so(spec_file):
    with pytest.raises(docs.DocsError, match="cannot read the packaged docs spec: the file is missing"):
        docs.get("vserver", "x")


def test_valid_spec_file_loads(spec_file):
    spec_file.write_text(json.dumps({"format": 1, "docs": [ROW, dict(ROW, params=None)]}), encoding="utf-8")
    assert docs.search("getServerInstanceList")["count"] == 1


def test_hint_never_raises(monkeypatch):
    def boom():
        raise RuntimeError("spec exploded")

    monkeypatch.setattr(docs, "_docs", boom)
    assert docs.hint("pub", "vserver", "getServerInstanceList") is None


def test_param_without_a_name_still_renders():
    assert docs._param_line({"type": "String", "required": "required"}) == "?* String"


def test_long_query_is_refused():
    docs.search("s" * docs.MAX_QUERY_CHARS)
    with pytest.raises(docs.DocsError, match="too long"):
        docs.search("server " * 30)
    with pytest.raises(docs.DocsError, match="too long"):
        docs.search("x " * 50_000)
    assert "too long" in asyncio.run(server.ncp_search_docs("server " * 30))["error"]


def test_hint_with_a_long_action_does_not_fail():
    action = "/getServerInstanceList" + "x" * 190
    assert docs.hint("pub", "vserver", action).startswith("no guide operation")


def test_repeated_query_words_are_one_concept():
    assert [raw for raw, _alts in docs._concepts("server server list SERVER")] == ["server", "list"]


@pytest.mark.parametrize("query, words", [
    ("MySQL", ["mysql"]),
    ("PostgreSQL instance", ["postgresql", "instance"]),
    ("k8s", ["k8s"]),
    ("getServerInstanceList", ["get", "server", "instance", "list"]),
    ("vserver", ["vserver"]),
    ("서버MySQL", ["서버", "mysql"]),
])
def test_query_words_keep_known_names_whole(query, words):
    assert docs._query_words(query) == words


def test_k8s_reaches_nks(monkeypatch):
    monkeypatch.setattr(docs, "_docs", lambda: RANKED)
    assert ("vnks", "/clusters/{uuid}") in _top("k8s cluster", 3)


@pytest.mark.parametrize("query, want", [
    ("server list", ("vserver", "/getServerInstanceList")),
    ("cache", ("vcache", "/getCloudCacheInstanceList")),
])
def test_generic_action_words_do_not_count_against_a_match(monkeypatch, query, want):
    # getServerInstanceList leaves only 'get' and 'instance' unmatched: generic words.
    monkeypatch.setattr(docs, "_docs", lambda: RANKED)
    assert _top(query) == [want]


@pytest.fixture
def packaged(monkeypatch):
    monkeypatch.undo()
    if not docs.SPEC.exists():
        pytest.skip("docs spec not generated (scripts/make_docs_spec.py)")
    docs._docs.cache_clear()


# Measured on the packaged spec before 0.8.3: the first result was the one in the comment.
@pytest.mark.parametrize("query, want", [
    ("서버 목록", ("vserver", "/getServerInstanceList")),                       # getServerSpecList
    ("로드밸런서 목록", ("vloadbalancer", "/getLoadBalancerInstanceList")),     # getLoadBalancerRuleList
    ("레디스 목록", ("vredis", "/getCloudRedisInstanceList")),                  # addCloudRedisUserList
    ("캐시 클러스터 목록", ("vcache", "/getCloudCacheInstanceList")),           # addCloudCacheUserList
    ("MySQL 인스턴스 목록", ("vmysql", "/getCloudMysqlInstanceList")),          # server getInstanceTagList
    ("mysql instance list", ("vmysql", "/getCloudMysqlInstanceList")),
    ("routing table", ("vpc", "/getRouteTableList")),                           # createRouteTable
    ("서버 인스턴스 목록", ("vserver", "/getServerInstanceList")),
    ("서버 정지", ("vserver", "/stopServerInstances")),
    ("로드밸런서 생성", ("vloadbalancer", "/createLoadBalancerInstance")),
    ("load balancer listener", ("vloadbalancer", "/getLoadBalancerListenerList")),
    ("getServerInstanceList", ("vserver", "/getServerInstanceList")),
    ("sub account", ("subaccount", "/sub-accounts")),
    ("캐시", ("vcache", "/getCloudCacheInstanceList")),
])
def test_packaged_spec_first_result(packaged, query, want):
    assert _top(query) == [want]


def test_packaged_spec_db_list_is_a_database_list(packaged):
    # Was getDbServerLogList (DB server logs) for every DB service.
    service, action = _top("DB 목록")[0]
    assert service in {"vmysql", "vpostgresql", "vmssql", "vmongodb"}
    assert action.endswith(("DatabaseList", "InstanceList")) and "Log" not in action


def test_packaged_spec_k8s_reaches_nks(packaged):
    # 'k8s' used to split into k, 8, s and matched nothing useful.
    assert ("vnks", "/clusters") in _top("k8s 클러스터 목록", 3)
    assert "vnks" in {s for s, _a in _top("k8s", 3)}
