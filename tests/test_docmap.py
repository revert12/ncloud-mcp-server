"""Connection rules from API guide pages to allowlisted services, and the packaged docs spec."""

import json
import re
from pathlib import Path

import pytest

from ncp_mcp import docmap, endpoints, guard

SPEC = Path(docmap.__file__).parent / "data" / "ncp_docs.json"


@pytest.mark.parametrize("zone,service,uri,action", [
    ("pub", "vpc", "/vpc/v2/getRouteTableList", "/getRouteTableList"),
    ("fin", "vpc", "/getRouteTableList", "/getRouteTableList"),          # under the base
    ("pub", "server", "{SERVER_API_URL}/getServerInstanceList", "/getServerInstanceList"),
    ("pub", "server", "${SERVER_API_URL}/getRootPassword", "/getRootPassword"),
    ("pub", "vloadbalancer", "getLoadBalancerListenerList", "/getLoadBalancerListenerList"),
    ("pub", "billing", "https://billingapi.apigw.ntruss.com/billing/v1/cost/getDemandCostList",
     "/cost/getDemandCostList"),
    ("pub", "billing", "/cost/getDemandCostList?x=1", "/cost/getDemandCostList"),
    ("pub", "vnks", "/vnks/v2/clusters/{uuid}", "/clusters/{uuid}"),
    ("pub", "server", "/server/v2/getNasVolumeInstanceList", "/getNasVolumeInstanceList"),
])
def test_action_for(zone, service, uri, action):
    assert docmap.action_for(zone, service, uri) == action


@pytest.mark.parametrize("zone,service,uri", [
    ("pub", "vnks", "/vnks/sgn-v2/clusters"),        # another region's base
    ("gov", "subaccount", "/api/krs-v2/groups"),     # southern region base (gov base is /api/v2)
    ("gov", "vredis", "/vcache/v2/getCloudCacheInstanceList"),  # another service's base
    ("pub", "billing", "https://other.apigw.ntruss.com/billing/v1/x"),  # another host
    ("pub", "vnks", "/vnks/v2"),                     # no action
])
def test_action_for_rejects(zone, service, uri):
    assert docmap.action_for(zone, service, uri) is None


def test_node_services_uses_deepest_prefix_and_strips_segments():
    assert docmap.node_services("pub", ["Compute", "Server (VPC)", "Server Instance"]) == ("vserver",)
    assert docmap.node_services("gov", ["Standardized API", "Management & Governance", "Sub Account "]) \
        == ("subaccount",)
    assert docmap.node_services("pub", ["Legacy API", "Compute", "Server (VPC)", "x"]) == ("vserver",)
    assert docmap.node_services("pub", ["Standardized API", "Platform", "Billing"]) == ()
    assert docmap.node_services("pub", ["Media", "Live Station"]) == ()


def test_assign_picks_service_by_base():
    path = ["Database", "Cloud DB for Cache", "x"]
    assert docmap.assign("fin", path, "/vredis/v2/getCloudRedisInstanceList") == \
        [("vredis", "/getCloudRedisInstanceList")]
    assert docmap.assign("fin", path, "/vcache/v2/getCloudCacheInstanceList") == \
        [("vcache", "/getCloudCacheInstanceList")]


def test_page_naming_one_service_explicitly_keeps_bare_actions_for_the_other():
    # pub Cloud DB for Cache: API v2 (/vcache/v2, Redis + Valkey) and v1 (/vredis/v2, Redis only).
    path = ["Legacy API", "Database", "Cloud DB for Cache (VPC)", "x"]
    both = ["/getCloudCacheBackupList", "/vredis/v2/getCloudRedisBackupList"]
    assert docmap.assign("pub", path, both) == [
        ("vcache", "/getCloudCacheBackupList"), ("vredis", "/getCloudRedisBackupList")]
    full = ["/vcache/v2/getCloudCacheInstanceList", "/vredis/v2/getCloudRedisInstanceList"]
    assert docmap.assign("pub", path, full) == [
        ("vcache", "/getCloudCacheInstanceList"), ("vredis", "/getCloudRedisInstanceList")]


def test_gov_cache_redis_typos_are_connected_to_vredis():
    path = ["Legacy API", "Database", "Cloud DB for Cache (VPC)", "x"]
    uris = ["/vcache/v2/addCloudCacheUserList", "/vcache/v2/addCloudRedisUserList"]
    assert docmap.assign("gov", path, uris) == [
        ("vcache", "/addCloudCacheUserList"), ("vredis", "/addCloudRedisUserList")]
    assert len(docmap.URI_FIXES) == 4
    # Only the government guide has these typos; elsewhere the URI is taken as written.
    assert docmap.assign("pub", path, uris[1:]) == [("vcache", "/addCloudRedisUserList")]


def test_bare_actions_still_go_to_every_service_of_a_page():
    # SourcePipeline: one page documents the Classic and the VPC service.
    path = ["Developer Tools", "SourcePipeline", "x"]
    assert docmap.assign("pub", path, ["/project"]) == [
        ("sourcepipeline", "/project"), ("vsourcepipeline", "/project")]


def _p(name, where="query"):
    return {"name": name, "in": where}


def test_param_blocks_start_at_the_first_repeated_name():
    ps = [_p("regionCode"), _p("cloudCacheInstanceNo"), _p("regionCode", "param"),
          _p("cloudRedisInstanceNo", "param")]
    # The same name under another location label still starts a new table (financial guide).
    assert docmap.param_blocks(ps) == [ps[:2], ps[2:]]
    assert docmap.param_blocks(ps[:2]) == [ps[:2]]


def test_split_params_matches_tables_to_services_by_name():
    cache = [_p("regionCode"), _p("cloudCacheInstanceNo"), _p("responseFormatType")]
    redis = [_p("regionCode"), _p("cloudRedisInstanceNo"), _p("responseFormatType")]
    both = ["vcache", "vredis"]
    assert docmap.split_params(both, cache + redis) == {"vcache": cache, "vredis": redis}
    # Order is not evidence: the tables are matched by their names.
    assert docmap.split_params(both, redis + cache) == {"vcache": cache, "vredis": redis}
    # One table named, the other not: only one assignment keeps Cache names out of vredis.
    plain = [_p("regionCode"), _p("responseFormatType")]
    assert docmap.split_params(both, cache + plain) == {"vcache": cache, "vredis": plain}
    # Identical tables need no evidence.
    assert docmap.split_params(both, plain + plain) == {"vcache": plain, "vredis": plain}
    # Tables that differ with no naming evidence: not guessed.
    other = [_p("regionCode", "param"), _p("responseFormatType", "param")]
    assert docmap.split_params(both, plain + other) == {"vcache": None, "vredis": None}
    # A table count that does not match the services: not guessed.
    assert docmap.split_params(both, cache) == {"vcache": None, "vredis": None}
    assert docmap.split_params(both, []) == {"vcache": [], "vredis": []}


def test_split_params_leaves_other_pages_whole():
    dup = [_p("name", "body"), _p("type", "body"), _p("name", "body")]  # flattened nested body
    assert docmap.split_params(["vnks"], dup) == {"vnks": dup}
    assert docmap.split_params(["sourcepipeline", "vsourcepipeline"], dup) ==         {"sourcepipeline": dup, "vsourcepipeline": dup}


def test_cache_and_nas_are_allowed_where_the_guides_document_them():
    assert "vcache" in endpoints.allowed_services("pub")
    assert endpoints.resolve("pub", "vcache") == ("ncloud.apigw.ntruss.com", "/vcache/v2")
    assert endpoints.resolve("fin", "vnas") == ("fin-ncloud.apigw.fin-ntruss.com", "/vnas/v2")
    assert docmap.node_services("fin", ["Legacy API", "Storage", "NAS", "Volume"]) == ("vnas",)


def test_nodes_name_only_allowlisted_services():
    for zone, nodes in docmap.NODES.items():
        allowed = set(endpoints.allowed_services(zone))
        for node, services in nodes.items():
            assert set(services) <= allowed, (zone, node)


# ---- packaged spec --------------------------------------------------------------

@pytest.fixture(scope="module")
def spec():
    if not SPEC.exists():
        pytest.skip("docs spec not generated (scripts/make_docs_spec.py)")
    return json.loads(SPEC.read_text(encoding="utf-8"))


def test_spec_rows_are_connected(spec):
    assert spec["format"] == 1
    assert set(spec["sources"]) == set(docmap.NODES)
    for d in spec["docs"]:
        assert d["service"] in endpoints.allowed_services(d["zone"]), d
        assert d["action"].startswith("/"), d
        assert guard.valid_action(re.sub(r"\{[^}]*\}", "x", d["action"])), d
        assert set(d["method"]) <= {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"}, d


def test_spec_has_facts_only(spec):
    allowed = {"zone", "service", "action", "method", "slug", "title", "params"}
    param_keys = {"name", "type", "required", "in", "values", "default"}
    for d in spec["docs"]:
        assert set(d) == allowed, d["slug"]
        for p in d["params"] or []:  # None: the guide's tables could not be attributed
            assert set(p) <= param_keys, (d["slug"], p)


def test_shared_gateway_actions_match_guard(spec):
    # Shared gateway: read exactly when the action is one verb-first segment with a read verb.
    for d in spec["docs"]:
        if not endpoints.is_shared(d["zone"], d["service"]):
            continue
        m = re.match(r"^/([a-z]+)[A-Z][A-Za-z0-9]*$", d["action"])
        expected = bool(m) and m.group(1) in guard.READ_VERBS
        assert guard.is_read_only("GET", d["action"], shared=True) is expected, d["action"]
        assert guard.is_read_only("POST", d["action"], shared=True) is expected, d["action"]


def test_rest_non_get_is_write(spec):
    for d in spec["docs"]:
        if endpoints.is_shared(d["zone"], d["service"]):
            continue
        for m in d["method"]:
            if m != "GET":
                assert not guard.is_read_only(m, d["action"], shared=False), (m, d["action"])


def test_cache_services_get_only_their_own_table(spec):
    rows = [d for d in spec["docs"] if d["service"] in docmap.PARAM_NAME_EXCLUDES]
    assert rows
    for d in rows:
        if d["params"] is None:
            continue
        word = docmap.PARAM_NAME_EXCLUDES[d["service"]]
        assert not [p["name"] for p in d["params"] if word in p["name"]], (d["zone"], d["action"])
        keys = [(p["name"], p.get("in")) for p in d["params"]]
        assert len(keys) == len(set(keys)), (d["zone"], d["service"], d["action"])
    # A shared page's title is the vcache action name; vredis rows get their own name. The one
    # left is a financial page connected to vredis only (getCloudCacheBackupList).
    assert sum("Cache" in d["title"] for d in rows if d["service"] == "vredis") <= 1
    # Unattributed tables stay rare; a jump means the guide layout changed.
    assert sum(d["params"] is None for d in rows) <= 4
    assert all(d["params"] is not None for d in spec["docs"]
               if d["service"] not in docmap.PARAM_NAME_EXCLUDES)
