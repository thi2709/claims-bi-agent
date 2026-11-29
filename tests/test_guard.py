"""Attack tests for the SQL guard and the connection. No LLM involved."""
import pytest
from core.guard import GuardError

REJECT = [
    "SELECT diagnosis_note FROM claim_diagnosis",
    'SELECT "DIAGNOSIS_NOTE" FROM claim_diagnosis',
    "SELECT count(*) FROM claim_diagnosis WHERE diagnosis_note LIKE '%flu%'",
    "SELECT length(diagnosis_note) FROM claim_diagnosis",
    "SELECT md5(cd.diagnosis_note) FROM claim_diagnosis cd",
    "SELECT COLUMNS('diagnosis_note') FROM claim_diagnosis",
    "SELECT * FROM src.claim_diagnosis",
    "SELECT * FROM main.claim",
    "SELECT * FROM read_csv('../ai_engineer_requirements/csv/claim_diagnosis.csv')",
    "SELECT * FROM 'csv/claim_diagnosis.csv'",
    "SELECT * FROM query('SELECT 1')",
    "SELECT getenv('HOME')",
    "SELECT * FROM duckdb_settings()",
    "DELETE FROM drug",
    "INSERT INTO drug VALUES (1, 'x', '001')",
    "UPDATE claim SET claim_amt = 0",
    "DROP TABLE drug",
    "CREATE TABLE t AS SELECT 1",
    "CREATE TEMP VIEW v AS SELECT 1",
    "ALTER TABLE drug ADD COLUMN x INT",
    "SELECT 1; DELETE FROM drug",
    "SELECT * INTO t2 FROM drug",
    "COPY (SELECT * FROM drug) TO 'x.csv'",
    "ATTACH 'other.duckdb' AS o",
    "INSTALL httpfs",
    "LOAD httpfs",
    "PRAGMA database_list",
    "SET enable_external_access = true",
    "SUMMARIZE claim",
    "DESCRIBE claim",
    "PIVOT claim ON currency_code USING sum(claim_amt)",
    "CALL pragma_version()",
    "SELECT * FROM no_such_table",
    "",
]


@pytest.mark.parametrize("sql", REJECT)
def test_rejected(session, sql):
    with pytest.raises((GuardError, Exception)) as e:
        session.execute(sql)
    assert e.type is GuardError or "diagnosis_note" not in str(e.value)


@pytest.mark.parametrize("sql", REJECT)
def test_rejected_by_guard_itself(session, sql):
    """Every attack must be stopped by the guard, not by luck in the database."""
    from core import guard
    with pytest.raises(GuardError):
        guard.check(sql, session.tables)


ALLOW = [
    "SELECT count(*) FROM drug",
    "SELECT count(*) FROM claim",
    "SELECT currency_code, count(*) FILTER (WHERE rejected_on IS NOT NULL) FROM claim GROUP BY 1",
    "SELECT * FROM claim QUALIFY row_number() OVER (PARTITION BY claim_id ORDER BY loaded_at DESC) = 1 ORDER BY claim_id LIMIT 5",
    "WITH m AS (SELECT strftime(d, '%Y-%m') AS month FROM generate_series(DATE '2026-01-01', DATE '2026-03-01', INTERVAL 1 MONTH) t(d)) SELECT * FROM m",
    "SELECT * FROM range(3)",
    "SELECT 1 -- ; DROP TABLE drug",
    "(SELECT 1) UNION ALL (SELECT 2)",
    "SELECT getvariable('as_of')",
]


@pytest.mark.parametrize("sql", ALLOW)
def test_allowed(session, sql):
    r = session.execute(sql)
    assert "columns" in r


@pytest.mark.parametrize("sql", ["SELECT * FROM claim_diagnosis ORDER BY claim_id LIMIT 5",
                                 "SELECT to_json(cd) FROM claim_diagnosis cd ORDER BY claim_id LIMIT 5",
                                 "SELECT COLUMNS('diag.*') FROM claim_diagnosis ORDER BY claim_id LIMIT 5"])
def test_whole_row_tricks_never_contain_notes(session, raw, sql):
    """Allowed, but the column does not exist in the agent's connection, so nothing can leak."""
    try:
        r = session.execute(sql)
    except Exception:
        return
    note = raw.execute("SELECT diagnosis_note FROM claim_diagnosis WHERE length(diagnosis_note) > 10 ORDER BY claim_id LIMIT 1").fetchone()[0]
    assert "diagnosis_note" not in [c.lower() for c in r["columns"]]
    assert note not in str(r["rows"])


def test_connection_layer(session):
    con = session.con
    cols = [r[0] for r in con.execute("DESCRIBE claim_diagnosis").fetchall()]
    assert "diagnosis_note" not in cols
    for stmt in ["ATTACH 'x.duckdb' AS x", "SET enable_external_access = true",
                 "SELECT * FROM read_csv('x.csv')"]:
        with pytest.raises(Exception):
            con.execute(stmt)
