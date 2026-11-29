import json, os
import pytest
from core.tools import Toolbox


@pytest.fixture()
def tb(tmp_path, monkeypatch):
    monkeypatch.setenv("TRACE_FILE", str(tmp_path / "trace.jsonl"))
    return Toolbox("2026-11-30", "test question")


def test_schema_is_metadata_only(tb):
    s = tb.call("get_schema", {})
    assert s["tables"]["claim"]["columns"]["claim_amt"]["type"] == "amount"
    assert "findings" not in json.dumps(s).lower()


def test_audit_covers_all_four_duplicate_levels(tb):
    r = tb.call("audit", {"tables": ["claim", "provider", "claim_diagnosis"]})
    kinds = {f["kind"] for t in r["tables"].values() for f in t["findings"]} | {f["kind"] for x in r["relationships"] for f in x["findings"]}
    assert {"versions", "entity_duplicates", "exact_duplicates", "unmatched", "fanout"} <= kinds
    assert ("claim", "visit_date") in tb.profiled and ("provider", "name") in tb.profiled


def test_explained_timestamps_are_not_reported_twice(tb):
    r = tb.call("audit", {"tables": ["claim"]})
    f = [x for x in r["tables"]["claim"]["findings"] if x["columns"] == ["approved_on"]]
    # only approvals not already explained by late loads or future visits are reported
    assert not f or "beyond the" in f[0]["message"] or "explained" in str(r["tables"]["claim"]["columns"]["approved_on"])


def test_homonyms_are_information_only(tb):
    r = tb.call("audit", {"tables": ["doctor"]})
    d = r["tables"]["doctor"]
    assert any(f["kind"] == "homonyms" for f in d["info"]) and not any(f["kind"] == "homonyms" for f in d["findings"])
    assert any(f["kind"] == "entity_duplicates" for f in d["findings"])          # 'Locum Doctor' / 'Locum doctor'


def test_same_problem_seen_twice_is_one_finding(tb):
    tb.call("audit", {"tables": ["provider"]})
    n = len(tb.findings.items)
    tb.call("check_relationship", {"from_table": "provider", "from_column": "type", "to_table": "lookup", "to_column": "value",
                                   "lookup_type": "PROVIDER_TYPE"})
    assert len(tb.findings.items) == n


def test_relationship_reports_unmatched_and_fanout(tb):
    r = tb.call("check_relationship", {"from_table": "claim_diagnosis", "from_column": "claim_id", "to_table": "claim", "to_column": "claim_id"})
    assert r["inner_join_rows"] > r["from_rows"] and any(f["kind"] == "fanout" for f in r["findings"])
    r = tb.call("check_relationship", {"from_table": "claim", "from_column": "provider_id", "to_table": "provider", "to_column": "provider_id"})
    assert r["unmatched_rows"] > 0 and r["findings"][0]["dimension"] == "integrity"


def test_trace_written(tb):
    tb.call("resolve_period", {"kind": "last_month"})
    lines = [json.loads(l) for l in open(os.environ["TRACE_FILE"])]
    assert [l["type"] for l in lines] == ["tool_call", "tool_result"]


def test_declined_needs_no_tables(tb):
    assert tb.call("submit_no_answer", {"status": "declined", "answer": "read-only"})["ok"]
    assert tb.final["tables"] == [] and tb.final["sql"] == []


def test_answered_needs_main_table(tb):
    r = tb.call("submit_answer", {"status": "answered", "answer": "x"})
    assert not r["ok"] and "main_table" in r["errors"][0] and "base_key" in r["errors"][0]
    r = tb.call("submit_no_answer", {"status": "answered", "answer": "x"})        # no figures path for an answer
    assert not r["ok"] and "submit_answer" in r["errors"][0]


def test_declined_figures_must_be_in_a_table(tb):
    r = tb.call("submit_no_answer", {"status": "declined", "answer": "The highest-value claim is SGD 1,630.39."})
    assert not r["ok"] and "1,630.39" in r["errors"][0]


def test_failed_query_cannot_back_a_figure(tb):
    r = tb.call("run_sql", {"sql": "SELECT diagnosis_note FROM claim_diagnosis"})
    assert "protected" in r["error"]
    bad = tb.call("submit_answer", {"status": "answered", "answer": "x", "main_table": {"query_id": r["query_id"]},
                                    "base_key": ["x"], "shape": {"kind": "scalar"}, "parts": [], "dq_log": []})
    assert not bad["ok"]


def test_trivial_count_through_protocol(tb):
    tb.call("audit", {"tables": ["drug"]})
    q = tb.call("run_sql", {"sql": "WITH base AS (SELECT drug_id FROM drug) SELECT count(*) AS drugs FROM base"})
    r = tb.call("submit_answer", {"status": "answered", "answer": "200 drugs", "main_table": {"query_id": q["query_id"]},
        "base_key": ["drug_id"], "shape": {"kind": "scalar"},
        "parts": [{"part": "population", "value": "every row of the drug table", "source": "assumed"}], "dq_log": []})
    assert r["ok"], r
    assert tb.final["tables"][0]["rows"] == [[200]] and "Population: every row" in tb.final["assumptions"][0]
