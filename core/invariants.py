"""Invariants every correct BI answer satisfies, on any schema. Checked by executing SQL and static analysis.

The query behind the main table must define a CTE named `base`: the population after every filter and treatment,
unique on the declared base_key, exposing the time field. The final SELECT aggregates and labels.
"""
import datetime as dt
import math
import re

from core.dictionary import TABLES
from core.periods import _months
from core.sqlscan import amount_uses, parse, scan, top_ctes
from core.timecheck import check_dates

ADDITIVE = {"sum", "count"}
TOTAL_LABEL = re.compile(r"^\s*(grand\s+)?(total|all|overall|sum)\s*$", re.I)
TREATMENTS = {"applied", "excluded", "accepted", "not_applicable"}
SHAPES = {"scalar", "breakdown", "top_n", "series", "comparison"}


def _close(a, b):
    return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=0.01)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def amount_columns():
    amounts, rates = set(), set()
    for t in TABLES.values():
        for c, m in t["columns"].items():
            if m.get("type") == "amount":
                amounts.add(c)
                rates.add(m["rate"].split(".")[-1])
    return amounts, rates


def event_tables():
    return {t for t, m in TABLES.items() if any(c.get("type") == "event_date" for c in m["columns"].values())}


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _aggregates(tree):
    """Aggregate projections of the outermost SELECT: {output column: (sql over base, additive?)}."""
    from sqlglot import exp
    out = {}
    sel = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
    for proj in sel.expressions:
        inner = proj.this if isinstance(proj, exp.Alias) else proj
        aggs = list(inner.find_all(exp.AggFunc))
        if not aggs:
            continue
        top = aggs[0]
        additive = isinstance(top, exp.Sum) or (isinstance(top, exp.Count) and not top.find(exp.Distinct))
        e = inner.copy()
        for c in e.find_all(exp.Column):
            c.set("table", None)
        out[proj.alias_or_name.lower()] = (e.sql(dialect="duckdb"), additive)
    return out


UNKNOWN_LABEL = re.compile(r"^\s*unknown\b", re.I)


def check(tb, sub, dq_log, main_sql, main_cols, main_rows, question, all_rows=None) -> list:
    """sub: the submission (base_key, time, shape, unit, overlapping_groups); main_rows: the main table as shown;
    all_rows: the same query before main_table.limit. Returns every violation found, in one go."""
    errs = []
    shape = sub.get("shape") or {}
    kind = shape.get("kind")
    if kind not in SHAPES:
        errs.append(f"shape.kind must be one of {sorted(SHAPES)}")
    if not sub.get("base_key"):
        errs.append("base_key is required: the column name(s) of base that are unique per row of base, e.g. [\"claim_id\"]")
    colidx = {c.lower(): i for i, c in enumerate(main_cols)}
    rows = main_rows
    if shape.get("group_by"):
        gi = [colidx[g.lower()] for g in shape["group_by"] if g.lower() in colidx]
        for g in shape["group_by"]:
            if g.lower() not in colidx:
                errs.append(f"shape.group_by {g!r} is not a column of the main table {main_cols}")
    else:                                            # label columns = columns holding text
        gi = [i for i in range(len(main_cols)) if any(isinstance(r[i], str) for r in rows)]
    measures = [i for i in range(len(main_cols)) if i not in gi and rows and all(_is_num(r[i]) or r[i] is None for r in rows)]

    # ---- base CTE ------------------------------------------------------------------------------------------------
    try:
        tree = parse(main_sql)
    except Exception as e:
        return errs + [f"could not parse the main query: {e}"]
    ctes = top_ctes(tree)
    names = [c.alias_or_name.lower() for c in ctes]
    if "base" not in names:
        return errs + ["the main query must define a CTE named base (the population after all filters "
                       "and treatments); the final SELECT then aggregates and labels base"]
    prefix = "WITH " + ",\n".join(c.sql(dialect="duckdb") for c in ctes[: names.index("base") + 1])

    def on_base(select_sql):
        return tb.session.con.execute(f"{prefix}\n{select_sql}").fetchall()

    try:
        cur = tb.session.con.execute(f"{prefix}\nSELECT * FROM base LIMIT 0")
        base_cols = [d[0].lower() for d in cur.description]
    except Exception as e:
        return errs + [f"base could not be evaluated: {str(e)[:200]}"]

    # ---- base_key: no row of base is counted twice -----------------------------------------------------------------
    key = [g for g in (sub.get("base_key") or [])]
    missing = [g for g in key if g.lower() not in base_cols]
    if missing:
        errs.append(f"base_key: base has no column {missing}; base columns are {base_cols}")
    elif key:
        n, d = on_base(f"SELECT count(*), count(DISTINCT ({', '.join(key)})) FROM base")[0]
        if n != d:
            errs.append(f"base_key: base has {n} rows but {d} distinct ({', '.join(key)}): rows are duplicated (unresolved "
                        "versions, duplicate records, a non-unique lookup, or a join that multiplies rows)")

    # ---- static scan: tables, joins, findings, units ----------------------------------------------------------------
    sc = scan(main_sql, tb.schema)
    used = sc["columns"]
    for j in sc["joins"]:
        used |= set(j["refs"])
    audited = set(tb.audited) | ({"lookup"} if any(r["to"][0] == "lookup" for r in tb.relationships) else set())
    unaudited = sorted({t for t in sc["tables"] | {t for t, _ in used} if t not in audited})
    if unaudited:
        errs.append(f"audit before use: the query reads tables that were not audited: {unaudited}; call audit(tables={unaudited})")
    for j in sc["joins"]:
        tabs = {t for t, _ in j["refs"]}
        if j["cross"] or len(tabs) < 2:
            continue
        rel = tb.relationship_for(j["refs"])
        if rel is None:
            errs.append(f"check_relationship before joining: {j['sql']}")
            continue
        if j["inner"]:
            for fid in rel["findings"]:
                f = tb.findings.items[fid]
                if f["dimension"] == "integrity" and (dq_log.get(fid) or {}).get("treatment") != "excluded":
                    errs.append(f"join preservation: {j['sql']} is an inner join but {fid} says {f['message']}; use a LEFT JOIN "
                                "with an 'Unknown' label, or log the exclusion as treatment 'excluded'")
    for fid, f in tb.findings.items.items():
        if f["level"] != "decide" or fid in dq_log:
            continue
        if f["scope"] == "table" and f["table"] in sc["tables"]:
            errs.append(f"dq_log is missing {fid}: {f['message']} (it is about the identity of {f['table']} rows, which this "
                        "query uses: say how it is handled, or why it does not change this answer)")
        elif f["scope"] == "column" and any((f["table"], c) in used for c in f["columns"]):
            errs.append(f"dq_log is missing {fid}: {f['table']}.{'/'.join(f['columns'])}: {f['message']}")
    for fid, e in dq_log.items():
        if fid not in tb.findings.items:
            errs.append(f"dq_log references unknown finding {fid}")
        elif e.get("treatment") not in TREATMENTS:
            errs.append(f"dq_log {fid}: treatment must be one of {sorted(TREATMENTS)}")
        elif not (e.get("how") or "").strip():
            errs.append(f"dq_log {fid}: say how it was handled (or why it does not matter)")
    if str(sub.get("unit") or "SGD").lower() != "local":
        amounts, rates = amount_columns()
        for expr in amount_uses(main_sql, amounts, rates):
            errs.append(f"units: {expr} computes with a local-currency amount without its rate; convert each row "
                        "(amount / rate) before aggregating, or set unit 'local' if the answer is meant in local currency")

    # ---- dates: timestamps compared by date, the load cutoff, never the system clock ------------------------------------
    errs += check_dates(main_sql, tb.session.con, tb.as_of, sc["tables"])

    # ---- time: the event date in base must stay inside the window -----------------------------------------------------
    as_of = dt.date.fromisoformat(tb.as_of)
    t = sub.get("time") or {}
    events = {c for tt, m in TABLES.items() if tt in sc["tables"] for c, cm in m["columns"].items() if cm.get("type") == "event_date"}
    if events:
        field = next((c for c in base_cols if c in events), None)
        if not field:
            errs.append(f"time: base must keep the event date ({', '.join(sorted(events))}) so the window can be checked; "
                        f"base columns are {base_cols}")
        else:
            try:
                end = dt.date.fromisoformat(str(t.get("end_exclusive"))[:10]) if t.get("end_exclusive") else as_of
                start = dt.date.fromisoformat(str(t["start"])[:10]) if t.get("start") else None
                if end > as_of:
                    errs.append(f"time: the window runs to {end} (exclusive), but the data is complete only up to the day before "
                                f"the as-of date {as_of}")
                mn, mx = on_base(f"SELECT CAST(min({field}) AS DATE), CAST(max({field}) AS DATE) FROM base")[0]
                if mx is not None and mx >= end:
                    errs.append(f"time: base contains {field} up to {mx}, outside the window (ends {end}, exclusive)")
                if start and mn is not None and mn < start:
                    errs.append(f"time: base contains {field} from {mn}, before the window start {start}")
            except Exception as e:
                errs.append(f"time: could not check the window: {str(e)[:150]}")

    # ---- shape and coverage on the main table ---------------------------------------------------------------------------
    if kind == "scalar" and len(rows) != 1:
        errs.append(f"shape scalar: the main table must have exactly 1 row, it has {len(rows)}")
    if kind in ("breakdown", "top_n", "series", "comparison"):
        if not gi:
            errs.append(f"shape {kind}: the main table has no label column to group by (name it in shape.group_by)")
        keys = [tuple(r[i] for i in gi) for r in rows]
        if any(v is None for k in keys for v in k):
            errs.append("coverage: a group label is NULL; label rows that cannot be attributed 'Unknown' (a total belongs in a "
                        "supporting table, not in the main table)")
        if any(isinstance(v, str) and TOTAL_LABEL.match(v) for k in keys for v in k):
            errs.append("shape: the main table contains a total row; put the total in a supporting table instead")
        if len(set(keys)) != len(keys):
            errs.append("shape: some groups appear more than once in the main table")
    if kind == "top_n":
        # Brief 5.2: the 'Unknown' group may be shown as a row or left out (and said so). So: exactly N named members,
        # plus at most one 'Unknown' row, which does not take a member's place.
        n_req = shape.get("n")
        m = re.search(r"\btop\s+(\d+)", question or "", re.I)
        if not n_req:
            errs.append("shape top_n: give shape.n, the N of the ranking")
        elif m and int(m.group(1)) != int(n_req):
            errs.append(f"shape top_n: the question asks for top {m.group(1)}, shape.n is {n_req}")
        unknown = lambda r: any(isinstance(r[i], str) and UNKNOWN_LABEL.match(r[i]) for i in gi)
        named = [r for r in rows if not unknown(r)]
        named_all = [r for r in (all_rows if all_rows is not None else rows) if not unknown(r)]
        if len(rows) - len(named) > 1:
            errs.append("shape top_n: more than one 'Unknown' row")
        if n_req:
            n_req = int(n_req)
            if len(named) > n_req:
                errs.append(f"shape top_n: {len(named)} named rows for top {n_req}; context belongs in a supporting table")
            elif len(named) < n_req and len(named_all) > len(named):
                errs.append(f"shape top_n: only {len(named)} named rows for top {n_req}; an 'Unknown' row may be added, but it "
                            "must not take a member's place")
        if measures and not any(all(not (_is_num(a) and _is_num(b) and a < b) for a, b in zip([r[i] for r in named], [r[i] for r in named][1:]))
                                for i in measures):
            errs.append("shape top_n: named rows are not sorted by the ranking measure (descending)")
    if kind in ("series", "comparison") and gi:
        try:
            is_period = lambda v: isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}(-\d{2})?.*", v) is not None
            pidx = next((i for i in gi if rows and all(is_period(str(r[i])) for r in rows)), None)
            start = str(t.get("start") or "")[:10]
            end = str(t.get("end_exclusive") or as_of.isoformat())[:10]
            months = _months(dt.date.fromisoformat(start), dt.date.fromisoformat(end)) if start else None
            if pidx is None:
                errs.append("shape: no label column holds periods (YYYY-MM or dates)")
            elif months is None:
                errs.append(f"shape {kind}: give time.start and time.end_exclusive (from resolve_period) for a time series")
            else:
                got = [str(r[pidx])[:7] for r in rows]
                others = [i for i in gi if i != pidx]
                if kind == "series" and got != months:
                    errs.append(f"shape series: periods must be exactly {months[0]}..{months[-1]} in order, one row each "
                                f"(got {got[:3]}...{got[-2:]}, {len(got)} rows)")
                if kind == "comparison":
                    ents = {tuple(str(r[i]) for i in others) for r in rows}
                    if sorted(set(got)) != months or len(rows) != len(months) * max(len(ents), 1):
                        errs.append(f"shape comparison: one row per period x entity ({len(months)} x {len(ents)} = "
                                    f"{len(months) * max(len(ents), 1)} rows), got {len(rows)}")
        except Exception as e:
            errs.append(f"shape: could not check periods: {str(e)[:120]}")
    if len(rows) > 1:
        for i in measures:
            vals = [r[i] for r in rows]
            if len(set(vals)) == 1:
                errs.append(f"shape: column {main_cols[i]} holds the same value on every row; move it to a supporting table")

    # ---- reconciliation: the main table's additive measures, re-computed over base ---------------------------------------
    if kind in ("breakdown", "series", "comparison") and not sub.get("overlapping_groups"):
        for col, (expr, additive) in _aggregates(tree).items():
            if not additive or col not in colidx:
                continue
            try:
                total = on_base(f"SELECT {expr} FROM base")[0][0] or 0
            except Exception:
                continue                                  # the aggregate uses columns that are not in base
            part = sum((r[colidx[col]] or 0) for r in rows)
            if not _close(total, part):
                errs.append(f"reconciliation: groups of {col} sum to {float(part):.2f} but {expr} over base is {float(total):.2f}; "
                            "base must hold exactly the population, and every row must fall in one group")
    return errs
