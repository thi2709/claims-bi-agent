"""Date rules, enforced in code because dates are where a plausible answer most easily goes wrong.

1. A timestamp column is compared through its date: CAST(col AS DATE) <op> date. Comparing a timestamp with a date
   silently means midnight, so the last day drops out (loaded_at <= '2026-11-30' misses that day's 02:00 load).
2. Load timestamps: the upper cutoff is load date <= as-of date. The as-of day's load carries yesterday's data, so it
   counts; later loads are not known yet. If the data holds later loads, the cutoff is required.
3. Never the system clock (CURRENT_DATE, now(), ...): every date comes from the as-of date.

Timestamp columns are read from the database's own column types; load columns come from the data dictionary.
"""
import datetime as dt

from sqlglot import exp

from core.dictionary import TABLES
from core.sqlscan import parse, with_renames

CLOCK = (exp.CurrentDate, exp.CurrentTimestamp, exp.CurrentTime)
CLOCK_NAMES = {"now", "today", "get_current_timestamp", "transaction_timestamp", "current_localtimestamp",
               "current_date", "current_timestamp", "getdate"}
COMPARISONS = (exp.GT, exp.GTE, exp.LT, exp.LTE, exp.EQ, exp.NEQ, exp.Between)


def timestamp_columns(con) -> set:
    rows = con.execute("SELECT DISTINCT lower(column_name) FROM duckdb_columns() WHERE data_type LIKE 'TIMESTAMP%'").fetchall()
    return {r[0] for r in rows}


def load_columns() -> dict:
    """{table: column} for the load timestamp of each table that has one."""
    return {t: c for t, m in TABLES.items() for c, cm in m["columns"].items() if cm.get("type") == "load_timestamp"}


def _bare(node, names):
    return isinstance(node, exp.Column) and node.name.lower() in names


def _as_date(node, names):
    """CAST(col AS DATE) / col::DATE / TRY_CAST(...) of one of the named columns."""
    return (isinstance(node, (exp.Cast, exp.TryCast)) and node.to.this == exp.DataType.Type.DATE
            and _bare(node.this, names))


def _clock(node):
    return any(isinstance(n, CLOCK) or (isinstance(n, exp.Anonymous) and (n.name or "").lower() in CLOCK_NAMES)
               for n in node.walk())


def _constant(node):
    return (node is not None and not list(node.find_all(exp.Column)) and not list(node.find_all(exp.Select))
            and not _clock(node))


def _holds(con, cmp, side, day):
    """Evaluate the comparison with the date-cast column replaced by DATE 'day'."""
    idx = next(i for i, n in enumerate(cmp.walk()) if n is side)
    probe = cmp.copy()
    target = list(probe.walk())[idx]
    target.replace(exp.cast(exp.Literal.string(day.isoformat()), exp.DataType.build("DATE")))
    try:
        return bool(con.execute(f"SELECT {probe.sql(dialect='duckdb')}").fetchone()[0])
    except Exception:
        return None


def check_dates(sql: str, con, as_of: str, tables_used=None) -> list:
    tree = parse(sql)
    errs = []
    if _clock(tree):
        errs.append(f"dates: the query reads the system clock (CURRENT_DATE, now() ...); every date comes from the as-of "
                    f"date ({as_of})")
    loads = load_columns()
    load_names = with_renames(tree, set(loads.values()))
    ts_names = with_renames(tree, timestamp_columns(con)) | load_names
    day = dt.date.fromisoformat(as_of)
    cutoff_ok, load_flagged = set(), False
    if tables_used is None:
        tables_used = {t.name.lower() for t in tree.find_all(exp.Table)}
    for cmp in tree.find_all(*COMPARISONS):
        sides = [cmp.this, cmp.args.get("low"), cmp.args.get("high")] if isinstance(cmp, exp.Between) \
            else [cmp.this, cmp.expression]
        others = [s for s in sides if _constant(s)]
        if not others:
            continue
        for s in sides:
            if _bare(s, ts_names):
                col = s.name.lower()
                load_flagged |= col in load_names
                fix = (f"CAST({col} AS DATE) <= DATE '{as_of}'" if col in load_names
                       else f"CAST({col} AS DATE) with a date")
                errs.append(f"dates: {cmp.sql(dialect='duckdb')} compares a timestamp with a value. Rule: timestamps are "
                            f"compared by their date, because a bare date means midnight and silently drops or adds a day; "
                            f"write {fix}")
            elif _as_date(s, load_names):
                far = _holds(con, cmp, s, day + dt.timedelta(days=36500))
                if far is None or far:
                    continue                                    # a lower bound only
                if _holds(con, cmp, s, day) and not _holds(con, cmp, s, day + dt.timedelta(days=1)):
                    cutoff_ok.add(s.this.name.lower())
                else:
                    load_flagged = True
                    errs.append(f"dates: {cmp.sql(dialect='duckdb')} is not the load cutoff; use "
                                f"CAST({s.this.name} AS DATE) <= DATE '{as_of}' (the as-of day's load carries yesterday's "
                                "data and counts; later loads are not known yet)")
    for t, c in loads.items():
        if t not in tables_used:
            continue
        if cutoff_ok & with_renames(tree, {c}):
            continue
        try:
            later = con.execute(f'SELECT count(*) FROM "{t}" WHERE CAST("{c}" AS DATE) > DATE \'{as_of}\'').fetchone()[0]
        except Exception:
            continue
        if later and not load_flagged:
            errs.append(f"dates: {t} holds {later} rows loaded after the as-of date; add the load cutoff "
                        f"CAST({c} AS DATE) <= DATE '{as_of}'")
    return errs
