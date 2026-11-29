"""Generalisation: a database with problems the agent and its authors never saw. The tools must surface every one
of them, and an analysis that ignores them must be rejected. No prompt text mentions any of these problems."""
import os, subprocess, sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def mess_db(tmp_path_factory):
    dst = tmp_path_factory.mktemp("mess") / "mess.duckdb"
    subprocess.run([sys.executable, str(ROOT / "eval" / "make_variant_db.py"), os.environ["CLAIMS_DB"], str(dst),
                    "--shift-days", "0", "--mess"], check=True, capture_output=True)
    return str(dst)


@pytest.fixture()
def tb(mess_db, monkeypatch):
    monkeypatch.setenv("CLAIMS_DB", mess_db)
    from core.tools import Toolbox
    return Toolbox("2026-11-30", "How many providers do we have by type?")


def found(tb, table, kind, column=None):
    return any(f["table"] == table and f["kind"] == kind and f["level"] == "decide" and (column is None or column in f["columns"])
               for f in tb.findings.items.values())


def test_every_injected_problem_is_surfaced(tb):
    r = tb.call("audit", {"tables": ["doctor", "provider", "claim", "claim_drug"]})
    assert found(tb, "doctor", "entity_duplicates")                    # duplicate doctors (case/punctuation)
    assert found(tb, "provider", "invalid_code", "type")               # unknown type code
    assert found(tb, "provider", "format", "country_code")             # lower-case country
    assert found(tb, "claim", "unmatched", "doctor_id")                # 'N/A' placeholder resolves nowhere
    assert ["N/A", 212] in r["tables"]["claim"]["columns"]["doctor_id"]["placeholders"]
    assert found(tb, "claim", "missing", "currency_rate")              # zero rates
    assert found(tb, "claim_drug", "exact_duplicates")                 # duplicate lines


def test_ignoring_a_new_problem_is_rejected(tb):
    tb.call("audit", {"tables": ["provider"]})
    sql = """WITH lk AS (SELECT DISTINCT CAST(try_cast(value AS BIGINT) AS BIGINT) AS code, descr FROM lookup WHERE type = 'PROVIDER_TYPE'),
             base AS (SELECT provider_id, type FROM provider)
             SELECT coalesce(l.descr, 'Unknown') AS provider_type, count(*) AS providers FROM base b LEFT JOIN lk l ON l.code = b.type GROUP BY 1"""
    q = tb.call("run_sql", {"sql": sql})
    r = tb.call("submit_answer", {"status": "answered", "answer": "x", "main_table": {"query_id": q["query_id"]},
                                  "base_key": ["provider_id"], "shape": {"kind": "breakdown"}, "dq_log": [],
                                  "parts": [{"part": "measure", "value": "providers", "source": "stated"}]})
    assert not r["ok"] and "dq_log is missing" in " ".join(r["errors"]) and "not in lookup" in " ".join(r["errors"])
