"""Check the read/write guard against every known NCP API.

Two sources, the API guides first:
  * guide: src/ncp_mcp/data/ncp_docs.json, every guide operation connected to an
    allowlisted service, all three zones (scripts/make_docs_spec.py)
  * sdk:   tests/data/ncp_sdk_apis.txt, official Go SDK APIs the guides do not document
           (scripts/refresh_sdk_apis.py)
When a refresh makes these tests fail, decide per API whether it is a read, a state change
or a credential, then update guard.py or the explicit sets below (see CONTRIBUTING.md).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from ncp_mcp import endpoints, guard

SPEC = Path(guard.__file__).parent / "data" / "ncp_docs.json"
SDK = Path(__file__).parent / "data" / "ncp_sdk_apis.txt"


def _key(path: str) -> str:
    """Placeholder names dropped: the guide and the SDK name them differently."""
    return re.sub(r"\{[^}]*\}", "{}", path)


def _rows() -> list[tuple[str, str, str, tuple[str, ...], str]]:
    """(source, zone, service, methods, action)."""
    rows = []
    for d in json.loads(SPEC.read_text(encoding="utf-8"))["docs"]:
        rows.append(("guide", d["zone"], d["service"], tuple(d["method"]), d["action"]))
    for line in SDK.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            svc, method, path = line.split()
            rows.append(("sdk", "pub", svc, (method.upper(),), path))
    return rows


ROWS = _rows()
SHARED = [r for r in ROWS if endpoints.is_shared(r[1], r[2])]
REST = [r for r in ROWS if not endpoints.is_shared(r[1], r[2])]

# Where each entry is documented: guide = API guide page, sdk = only in the SDK list.

# REST services that change state over GET. ncp_read must block every one of these.
STATE_CHANGING_GETS = {
    ("vcdss", "/cluster/disableBrokerNodePublicEndpoint/{}"),  # guide
    ("vcdss", "/cluster/disablePublicDomain/{}"),               # guide
    ("vcdss", "/cluster/enablePublicDomain/{}"),                # guide
    ("vcdss", "/cluster/restartAllServices/{}"),                # guide
    ("vcdss", "/cluster/restartCMAKService/{}"),                # sdk
    ("vcdss", "/cluster/restartKafkaService/{}"),               # guide
    ("vses", "/cluster/restartElasticsearchCluster/{}"),        # sdk
    ("vses", "/import/stopDataImportJob/{}"),                   # sdk
    ("vses", "/snapshot/releaseSnapshotScheduling/{}"),         # sdk
    ("vses2", "/cluster/restartCluster/{}"),                    # sdk
    ("vses2", "/cluster/restartSearchEngineCluster/{}"),        # guide
    ("vses2", "/import/stopDataImportJob/{}"),                  # guide
    ("vses2", "/snapshot/releaseSnapshotScheduling/{}"),        # guide
}

# Reads that ncp_read blocks on purpose (callable through ncp_write + allowlist).
BLOCKED_READS = {
    # 'download' is not a read verb: it would also open shared-gateway downloadDmsFile.
    ("vcdss", "/cluster/downloadCertificate/{}"),  # guide
}

# Reads that return credentials.
SENSITIVE = {
    ("server", "/getRootPassword"),                      # guide
    ("server", "/getRootPasswordServerInstanceList"),    # sdk
    ("vserver", "/getRootPassword"),                     # guide
    ("vserver", "/getRootPasswordServerInstanceList"),   # guide
    ("vnks", "/clusters/{}/kubeconfig"),                 # guide
    ("vnks", "/clusters/{}/kubeconfig/reset"),           # guide (PATCH: a write anyway)
}


def test_sources_loaded():
    by_source = {s: sum(1 for r in ROWS if r[0] == s) for s in ("guide", "sdk")}
    assert by_source["guide"] > 1000, by_source
    assert by_source["sdk"] > 0, by_source
    assert {r[1] for r in ROWS if r[0] == "guide"} == {"pub", "gov", "fin"}


def test_every_service_is_allowlisted():
    missing = {(z, s) for _, z, s, _, _ in ROWS if s not in endpoints.allowed_services(z)}
    assert not missing, f"services missing from endpoints.py: {sorted(missing)}"


def test_sdk_rows_are_not_in_the_guide():
    guide = {(s, _key(a).rstrip("/")) for src, z, s, _, a in ROWS if src == "guide" and z == "pub"}
    dup = [r for r in ROWS if r[0] == "sdk" and (r[2], _key(r[4]).rstrip("/")) in guide]
    assert not dup, f"documented in the guide now, refresh the SDK list: {dup}"


def test_explicit_sets_still_exist():
    known = {(s, _key(a)) for _, _, s, _, a in ROWS}
    stale = (STATE_CHANGING_GETS | BLOCKED_READS | SENSITIVE) - known
    assert not stale, f"no longer in the guide or the SDK, remove from this test: {sorted(stale)}"


@pytest.mark.parametrize("source,zone,svc,methods,action", SHARED)
def test_shared_gateway_action(source, zone, svc, methods, action):
    # A read is one segment starting with "get"; the gateway takes GET and POST alike.
    is_read = re.fullmatch(r"/get[A-Z][A-Za-z0-9]*", action) is not None
    assert guard.is_read_only("GET", action, shared=True) is is_read
    assert guard.is_read_only("POST", action, shared=True) is is_read


@pytest.mark.parametrize("source,zone,svc,methods,action", REST)
def test_rest_action(source, zone, svc, methods, action):
    if not methods:
        pytest.skip("method not documented")
    for method in methods:
        if method != "GET":
            expected = False
        else:
            expected = (svc, _key(action)) not in STATE_CHANGING_GETS | BLOCKED_READS
        assert guard.is_read_only(method, action, shared=False) is expected, method


def test_sensitive_set_matches_guard():
    flagged = {(s, _key(a)) for _, _, s, _, a in ROWS if guard.is_sensitive(a)}
    assert flagged == SENSITIVE


# ---- 0.9.1: a state-changing segment spelled in another case is still a write ---------------

def _camel_segments(rows):
    for _, zone, svc, methods, action in rows:
        for seg in action.split("/"):
            m = re.match(r"([a-z]+)[A-Z]", seg)
            if m:
                yield zone, svc, methods, seg, m.group(1)


def test_write_verbs_cover_every_verb_in_the_data():
    # Every first word of a non-read camelCase action is in WRITE_VERBS, except the nouns
    # 'config' (configGroup) and 'time' (timeZone). A refresh that adds a verb fails here.
    verbs = {v for *_, v in _camel_segments(ROWS)} - guard.READ_VERBS
    assert verbs - guard.WRITE_VERBS == {"config", "time"}
    assert not guard.WRITE_VERBS & guard.READ_VERBS


def _variants(seg):
    return {seg.lower(), seg.upper(), seg[0].upper() + seg[1:], "_" + seg,
            re.sub(r"([A-Z])", lambda m: "-" + m.group(1).lower(), seg)}


@pytest.mark.parametrize("svc,action", sorted(STATE_CHANGING_GETS))
def test_state_changing_get_in_another_case_is_blocked(svc, action):
    head, seg, tail = action.rsplit("/", 2)[0], action.split("/")[2], "/1"
    for variant in _variants(seg):
        path = f"{head}/{variant}{tail}"
        assert guard.is_read_only("GET", path) is False, path


def test_every_non_read_rest_segment_in_another_case_is_blocked():
    missed = []
    for zone, svc, _, seg, verb in _camel_segments(REST):
        if verb in guard.READ_VERBS | {"config", "time"}:  # reads, and the two nouns
            continue
        missed += [(svc, v) for v in _variants(seg) if guard.is_read_only("GET", f"/x/{v}/1")]
    assert not missed


def test_documented_rest_reads_stay_reads_in_another_case():
    # The case-blind rule only knows verbs NCP actions really start with, so no documented
    # read becomes a write when written in lowercase or uppercase either.
    for _, zone, svc, methods, action in REST:
        if "GET" not in methods or (svc, _key(action)) in STATE_CHANGING_GETS | BLOCKED_READS:
            continue
        for variant in (action.lower(), action.upper()):
            assert guard.is_read_only("GET", variant) is True, (svc, variant)
