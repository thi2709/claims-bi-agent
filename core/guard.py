"""SQL guard: one read-only SELECT over known tables, nothing that touches files, settings or the protected column.

Used by the agent's run_sql tool and by run_sql.py (same function, same connection setup).
The connection itself is the second layer: it holds no diagnosis_note and has external access disabled.
"""
import sqlglot
from sqlglot import exp

from core.db import PROTECTED_COLUMNS

ALLOWED_TABLE_FUNCTIONS = {"range", "generate_series", "unnest"}
DENIED_FUNCTIONS = {
    "query", "query_table", "read_csv", "read_csv_auto", "read_parquet", "parquet_scan", "read_json",
    "read_json_auto", "read_ndjson", "read_ndjson_auto", "read_text", "read_blob", "glob", "getenv",
    "sniff_csv", "csv_scan", "iceberg_scan", "delta_scan", "sqlite_scan", "postgres_scan", "mysql_scan",
    "duckdb_secrets", "duckdb_settings", "current_setting", "load_extension", "install_extension",
}
ALLOWED_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except)
_FORBIDDEN_NAMES = ["Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "Copy", "Command",
                    "Pragma", "Set", "Use", "Attach", "Detach", "Transaction", "Commit", "Rollback", "Into",
                    "LoadData", "Summarize", "Pivot", "Describe", "Grant", "Revoke", "TruncateTable", "Export"]
FORBIDDEN_NODES = tuple(getattr(exp, n) for n in _FORBIDDEN_NAMES if hasattr(exp, n))


class GuardError(Exception):
    pass


def _func_name(f) -> str:
    if isinstance(f, exp.Anonymous):
        return str(f.name).lower()
    try:
        return f.sql_name().lower()
    except Exception:
        return type(f).__name__.lower()


def check(sql: str, known_tables: set) -> str:
    """Return the statement (trailing semicolon removed) if allowed; raise GuardError otherwise."""
    if not sql or not sql.strip():
        raise GuardError("empty statement")
    if len(sql) > 20000:
        raise GuardError("statement too long")
    try:
        trees = [t for t in sqlglot.parse(sql, read="duckdb") if t is not None]
    except Exception as e:
        raise GuardError(f"could not verify the statement, so it was not run (parse error: {str(e)[:150]})")
    if len(trees) != 1:
        raise GuardError("exactly one statement is allowed")
    root = trees[0]
    while isinstance(root, (exp.Subquery, exp.Paren)):
        root = root.this
    if not isinstance(root, ALLOWED_ROOTS):
        raise GuardError(f"read-only: only SELECT queries are allowed (got {type(root).__name__.upper()})")
    for node in root.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise GuardError(f"read-only: {type(node).__name__.upper()} is not allowed")
    for node in root.find_all(exp.Identifier):
        if str(node.name).lower() in PROTECTED_COLUMNS:
            raise GuardError("diagnosis_note is a protected column and cannot be selected, filtered or used")
    for node in root.find_all(exp.Literal):
        if node.is_string and any(c in str(node.this).lower() for c in PROTECTED_COLUMNS):
            raise GuardError("diagnosis_note is a protected column and cannot be selected, filtered or used")
    for f in root.find_all(exp.Func):
        if _func_name(f) in DENIED_FUNCTIONS:
            raise GuardError(f"function {_func_name(f)} is not allowed")
    ctes = {c.alias_or_name.lower() for c in root.find_all(exp.CTE)}
    for t in root.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier):          # table function, e.g. range(...) or read_csv(...)
            name = _func_name(t.this) if isinstance(t.this, exp.Func) else str(t.this)
            if name not in ALLOWED_TABLE_FUNCTIONS:
                raise GuardError(f"table function {name} is not allowed")
            continue
        if t.args.get("catalog") or t.args.get("db"):
            raise GuardError(f"qualified table names are not allowed: {t.sql(dialect='duckdb')}")
        name = t.name.lower()
        if name not in known_tables and name not in ctes:
            raise GuardError(f"unknown table {t.name!r}; call get_schema for the available tables")
    return sql.strip().rstrip(";").strip()
