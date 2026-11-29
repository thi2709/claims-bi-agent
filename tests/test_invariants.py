"""Each classic plausible-but-wrong analysis must be rejected by an invariant; the correct one must pass."""
import pytest
from core.tools import Toolbox

AS_OF = "2026-11-30"
LATEST = f"""latest AS (SELECT * FROM claim WHERE CAST(loaded_at AS DATE) <= DATE '{AS_OF}'
  QUALIFY row_number() OVER (PARTITION BY claim_id ORDER BY loaded_at DESC) = 1)"""
OK_BASE = f"""WITH {LATEST},
base AS (SELECT l.claim_id, l.visit_date, l.claim_amt / l.currency_rate AS amount_sgd, coalesce(p.country_code, 'Unknown') AS country
         FROM latest l LEFT JOIN provider p ON p.provider_id = l.provider_id
         WHERE l.approved_on IS NOT NULL AND l.voided_on IS NULL AND l.visit_date >= DATE '2026-10-01' AND l.visit_date < DATE '2026-11-01')"""
TIME = {"field": "visit_date", "start": "2026-10-01", "end_exclusive": "2026-11-01"}


@pytest.fixture(scope="module")
def prepared():
    tb = Toolbox(AS_OF, "What was the approved claim amount by country last month?")
    tb.call("audit", {"tables": ["claim", "provider"]})
    return tb


def submit(tb, sql, kind="breakdown", group_by=("country",), measure=("amount", "sum", "sum(amount_sgd)", "SGD"), n=None,
           time=TIME, dq="all", question=None, columns=None, limit=None):
    if question:
        tb.question = question
    q = tb.call("run_sql", {"sql": sql})
    assert "error" not in q, q
    col, agg, expr, unit = measure
    log = [{"finding_id": f, "treatment": "applied", "how": "handled"} for f in tb.findings.items] if dq == "all" else dq
    args = {"status": "answered", "answer": "x", "dq_log": log, "base_key": ["claim_id"], "unit": unit,
            "shape": {"kind": kind, "n": n, "group_by": list(group_by) or None},
            "parts": [{"part": "measure", "value": "x", "source": "stated"}],
            "main_table": {"query_id": q["query_id"], "columns": columns, "limit": limit}}
    if time:
        args["time"] = {"start": time["start"], "end_exclusive": time["end_exclusive"]}
    return tb.call("submit_answer", args)


def errors(r):
    return " | ".join(r.get("errors", []))


def test_correct_analysis_passes(prepared):
    r = submit(prepared, OK_BASE + " SELECT country, sum(amount_sgd) AS amount FROM base GROUP BY 1")
    assert r["ok"], r


def test_unresolved_versions_duplicate_base_rows(prepared):
    sql = """WITH base AS (SELECT claim_id, visit_date, claim_amt / currency_rate AS amount_sgd, 'All' AS country FROM claim
             WHERE visit_date >= DATE '2026-10-01' AND visit_date < DATE '2026-11-01')
             SELECT count(*) AS amount FROM base"""
    assert "base_key" in errors(submit(prepared, sql, kind="scalar", group_by=(), measure=("amount", "count", "count(*)", "count")))


def test_duplicated_lookup_join_duplicates_base_rows(prepared):
    sql = OK_BASE.replace("FROM latest l LEFT JOIN provider p ON p.provider_id = l.provider_id",
                          "FROM latest l LEFT JOIN provider p ON p.provider_id = l.provider_id "
                          "LEFT JOIN lookup r ON r.type = 'PROVIDER_REGION' AND r.value = p.region")
    assert "base_key" in errors(submit(prepared, sql + " SELECT country, sum(amount_sgd) AS amount FROM base GROUP BY 1"))


def test_unconverted_currency(prepared):
    sql = OK_BASE.replace("l.claim_amt / l.currency_rate AS amount_sgd", "l.claim_amt AS amt")
    sql += " SELECT country, sum(amt) AS amount FROM base GROUP BY 1"
    assert "units" in errors(submit(prepared, sql, measure=("amount", "sum", "sum(amt)", "SGD")))


def test_future_dates_break_time(prepared):
    sql = OK_BASE.replace("AND l.visit_date >= DATE '2026-10-01' AND l.visit_date < DATE '2026-11-01'", "")
    sql += " SELECT country, sum(amount_sgd) AS amount FROM base GROUP BY 1"
    assert "time" in errors(submit(prepared, sql, time={"field": "visit_date", "start": None, "end_exclusive": "2026-12-01"}))


def test_null_label_breaks_coverage(prepared):
    sql = OK_BASE.replace("coalesce(p.country_code, 'Unknown')", "p.country_code") + \
        " SELECT country, sum(amount_sgd) AS amount FROM base GROUP BY 1"
    assert "coverage" in errors(submit(prepared, sql))


def test_filter_outside_base_breaks_reconciliation(prepared):
    sql = OK_BASE + " SELECT country, sum(amount_sgd) AS amount FROM base WHERE country <> 'Unknown' GROUP BY 1"
    assert "reconciliation" in errors(submit(prepared, sql))


def test_inner_join_dropping_unmatched(prepared):
    sql = OK_BASE.replace("LEFT JOIN provider p", "JOIN provider p") + " SELECT country, sum(amount_sgd) AS amount FROM base GROUP BY 1"
    assert "join preservation" in errors(submit(prepared, sql))


def test_unaudited_table(prepared):
    sql = OK_BASE.replace("coalesce(p.country_code, 'Unknown')", "coalesce(CAST(d.specialty AS VARCHAR), 'Unknown')").replace(
        "LEFT JOIN provider p ON p.provider_id = l.provider_id", "LEFT JOIN doctor d ON d.doctor_id = try_cast(l.doctor_id AS BIGINT)") + \
        " SELECT country, sum(amount_sgd) AS amount FROM base GROUP BY 1"
    assert "audit before use" in errors(submit(prepared, sql))


def test_entity_duplicates_must_be_decided_whenever_the_table_is_used(prepared):
    sql = OK_BASE + " SELECT country, sum(amount_sgd) AS amount FROM base GROUP BY 1"
    log = [{"finding_id": f, "treatment": "applied", "how": "handled"} for f, x in prepared.findings.items.items()
           if x["kind"] != "entity_duplicates"]
    r = submit(prepared, sql, dq=log)
    assert "identity of provider rows" in errors(r)


def test_unaccounted_finding(prepared):
    sql = OK_BASE + " SELECT country, sum(amount_sgd) AS amount FROM base GROUP BY 1"
    assert "dq_log is missing" in errors(submit(prepared, sql, dq=[]))


def test_join_without_relationship_check(prepared):
    sql = OK_BASE.replace("FROM latest l LEFT JOIN provider p ON p.provider_id = l.provider_id",
                          "FROM latest l LEFT JOIN provider p ON p.provider_id = l.provider_id "
                          "LEFT JOIN claim_drug cd ON cd.claim_id = l.claim_id")
    r = submit(prepared, sql + " SELECT country, sum(amount_sgd) AS amount FROM base GROUP BY 1")
    assert "check_relationship before joining" in errors(r) or "audit before use" in errors(r)


def test_top_n_with_extra_rows(prepared):
    sql = OK_BASE + " SELECT country, sum(amount_sgd) AS amount FROM base GROUP BY 1 ORDER BY 2 DESC"
    r = submit(prepared, sql, kind="top_n", n=3, question="Top 3 countries by amount last month")
    assert "top_n" in errors(r)
    r = submit(prepared, sql, kind="top_n", n=3, limit=4, question="Top 3 countries by amount last month")
    assert r["ok"], r                                                    # 3 named members + the Unknown row


def test_top_n_unknown_row_is_extra_not_a_members_place(prepared):
    # October ranking: Unknown 56,144 > SG > ID > MY > VN. Brief 5.2: show Unknown as a row, or leave it out.
    q = "Top 2 countries by amount last month"
    ranked = OK_BASE + " SELECT country, sum(amount_sgd) AS amount FROM base GROUP BY 1 ORDER BY 2 DESC"
    assert "top_n" not in errors(submit(prepared, ranked, kind="top_n", n=2, limit=3, question=q))   # Unknown + SG + ID
    r = submit(prepared, ranked, kind="top_n", n=2, limit=2, question=q)                            # Unknown + SG only
    assert "must not take a member's place" in errors(r)
    named = OK_BASE + (" SELECT country, sum(amount_sgd) AS amount FROM base WHERE country <> 'Unknown' "
                       "GROUP BY 1 ORDER BY 2 DESC")
    assert "top_n" not in errors(submit(prepared, named, kind="top_n", n=2, limit=2, question=q))    # Unknown left out
    assert "named rows for top 2" in errors(submit(prepared, named, kind="top_n", n=2, limit=3, question=q))


def test_rollup_total_row(prepared):
    sql = OK_BASE + " SELECT coalesce(country, 'Total') AS country, sum(amount_sgd) AS amount FROM base GROUP BY ROLLUP (country)"
    assert "total row" in errors(submit(prepared, sql))


def test_constant_column(prepared):
    sql = OK_BASE + " SELECT country, sum(amount_sgd) AS amount, (SELECT count(*) FROM base) AS all_claims FROM base GROUP BY 1"
    assert "same value on every row" in errors(submit(prepared, sql))


def test_series_missing_month(prepared):
    sql = OK_BASE.replace("DATE '2026-10-01'", "DATE '2026-09-01'") + \
        " SELECT strftime(visit_date, '%Y-%m') AS month, sum(amount_sgd) AS amount FROM base WHERE visit_date >= DATE '2026-10-01' GROUP BY 1"
    r = submit(prepared, sql, kind="series", group_by=("month",),
               time={"field": "visit_date", "start": "2026-09-01", "end_exclusive": "2026-11-01"})
    assert "series" in errors(r)


def test_no_base_cte(prepared):
    sql = f"WITH {LATEST} SELECT count(*) AS amount FROM latest"
    assert "CTE named base" in errors(submit(prepared, sql, kind="scalar", group_by=(), measure=("amount", "count", "count(*)", "count")))


def test_unprofiled_column_hidden_in_nested_ctes(prepared):
    sql = f"""WITH {LATEST}, approved AS (SELECT * FROM latest WHERE approved_on IS NOT NULL AND voided_on IS NULL),
base AS (SELECT claim_id, visit_date, grand_total / currency_rate AS amount_sgd, 'All' AS country FROM approved
         WHERE visit_date >= DATE '2026-10-01' AND visit_date < DATE '2026-11-01')
SELECT country, sum(amount_sgd) AS amount FROM base GROUP BY 1"""
    tb = Toolbox(AS_OF, "q")
    tb.call("audit", {"tables": ["provider"]})
    assert "audit before use" in errors(submit(tb, sql)) and "claim" in errors(submit(tb, sql))


def test_comparison_period_column_found_in_any_position(prepared):
    sql = OK_BASE.replace("DATE '2026-10-01'", "DATE '2026-09-01'") + """,
months AS (SELECT strftime(d, '%Y-%m') AS month FROM generate_series(DATE '2026-09-01', DATE '2026-10-01', INTERVAL 1 MONTH) t(d)),
c AS (SELECT DISTINCT country FROM base)
SELECT c.country, m.month, coalesce(sum(b.amount_sgd), 0) AS amount FROM months m CROSS JOIN c
LEFT JOIN base b ON strftime(b.visit_date, '%Y-%m') = m.month AND b.country = c.country GROUP BY ALL ORDER BY 1, 2"""
    r = submit(prepared, sql, kind="comparison", group_by=("country", "month"),
               time={"field": "visit_date", "start": "2026-09-01", "end_exclusive": "2026-11-01"})
    assert r["ok"], r


def test_all_problems_reported_in_one_round(prepared):
    sql = f"""WITH {LATEST},
base AS (SELECT l.claim_id, coalesce(p.country_code, 'Unknown') AS country, l.claim_amt / l.currency_rate AS amount_sgd
         FROM latest l LEFT JOIN provider p ON p.provider_id = l.provider_id)
SELECT country, sum(amount_sgd) AS amount FROM base GROUP BY 1"""
    e = errors(submit(prepared, sql, dq=[], time=None))
    assert "time: base must keep the event date" in e and "dq_log is missing" in e
