"""Connection: an in-memory DuckDB holding a copy of the source tables WITHOUT diagnosis_note.

The source file (CLAIMS_DB) is attached READ_ONLY, copied, then detached, so the agent's connection can neither write
to it nor reach the sensitive column. External access (files, HTTP, ATTACH) is then switched off and locked.
Tables keep their original names and columns, so the agent's SQL runs unchanged on the raw database file.
"""
import datetime as dt
import os

import duckdb

from contract import db_path

SOURCE_TABLES = ["lookup", "provider", "doctor", "ref_icd", "drug", "claim", "claim_diagnosis", "claim_drug"]
PROTECTED_COLUMNS = {"diagnosis_note"}


def parse_as_of(as_of: str) -> dt.date:
    try:
        return dt.date.fromisoformat(str(as_of)[:10])
    except ValueError:
        raise ValueError(f"as_of must be YYYY-MM-DD, got {as_of!r}")


def connect() -> duckdb.DuckDBPyConnection:
    path = db_path()
    if not os.path.exists(path):
        raise FileNotFoundError(f"database not found: {path} (set CLAIMS_DB)")
    con = duckdb.connect(":memory:")
    con.execute(f"ATTACH '{path.replace(chr(39), chr(39) * 2)}' AS src (READ_ONLY)")
    for t in SOURCE_TABLES:
        cols = [r[0] for r in con.execute(
            "SELECT column_name FROM duckdb_columns() WHERE database_name = 'src' AND table_name = ? ORDER BY column_index",
            [t]).fetchall()]
        if not cols:
            raise RuntimeError(f"table {t} not found in {path}")
        keep = ", ".join(f'"{c}"' for c in cols if c.lower() not in PROTECTED_COLUMNS)
        con.execute(f'CREATE TABLE "{t}" AS SELECT {keep} FROM src.main."{t}"')
    con.execute("DETACH src")
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")
    return con


def object_names(con) -> set:
    rows = con.execute("SELECT table_name FROM duckdb_tables() WHERE NOT internal").fetchall()
    return {r[0].lower() for r in rows}


def table_columns(con) -> dict:
    out = {}
    for t, c, typ in con.execute(
            "SELECT table_name, column_name, data_type FROM duckdb_columns() WHERE NOT internal ORDER BY table_name, column_index").fetchall():
        out.setdefault(t.lower(), {})[c.lower()] = typ
    return out
