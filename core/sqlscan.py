"""Static analysis of a SELECT: which source columns it reads, how they are joined, where amounts are used.
Uses sqlglot's qualifier and scopes, so it works for any schema."""
import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope


def parse(sql):
    return sqlglot.parse_one(sql, read="duckdb")


def top_ctes(tree):
    w = tree.args.get("with") or tree.args.get("with_")
    return list(w.expressions) if w else []


def _resolve(source):
    """Map a scope source to a base table name: a table, or a CTE/subquery that reads exactly one table without joins."""
    if isinstance(source, exp.Table):
        return source.name.lower() if isinstance(source.this, exp.Identifier) else None
    if isinstance(source, Scope):
        selected = [src for _, src in source.selected_sources.values()]   # only what this scope reads in FROM/JOIN
        joins = source.expression.args.get("joins") if isinstance(source.expression, exp.Select) else None
        if len(selected) == 1 and not joins:
            return _resolve(selected[0])
    return None


def scan(sql: str, schema: dict) -> dict:
    """Return {"columns": {(table, col)}, "joins": [...], "tables": {...}} for the statement."""
    tree = parse(sql)
    try:
        tree = qualify(tree, dialect="duckdb", schema=schema, expand_stars=False, validate_qualify_columns=False,
                       quote_identifiers=False, identify=False)
    except Exception:
        pass
    cols, joins, tables = set(), [], set()
    for scope in traverse_scope(tree):
        for name, src in scope.sources.items():
            t = _resolve(src) if isinstance(src, exp.Table) else None
            if t and t in schema:
                tables.add(t)
        selected = {name: src for name, (_, src) in scope.selected_sources.items()}
        for c in scope.columns:
            src = selected.get(c.table) or scope.sources.get(c.table)
            if src is None and not c.table and len(selected) == 1:
                src = next(iter(selected.values()))
            t = _resolve(src) if src is not None else None
            if t in schema and c.name.lower() in schema[t]:
                if isinstance(src, exp.Table) or c.name.lower() in schema[t]:
                    cols.add((t, c.name.lower()))
        sel = scope.expression
        if isinstance(sel, exp.Select):
            for j in sel.args.get("joins") or []:
                on = j.args.get("on")
                side = (j.side or "").upper()
                kind = (j.kind or "").upper()
                inner = side == "" and kind in ("", "INNER")
                refs = []
                if on is not None:
                    for c in on.find_all(exp.Column):
                        src = scope.sources.get(c.table)
                        t = _resolve(src) if src is not None else None
                        if t in schema and c.name.lower() in schema[t]:
                            refs.append((t, c.name.lower()))
                joined = j.this
                joins.append({"inner": inner, "cross": kind == "CROSS", "refs": refs,
                              "sql": j.sql(dialect="duckdb")[:160]})
    return {"columns": cols, "joins": joins, "tables": tables, "tree": tree}


def with_renames(tree, names: set) -> set:
    """The given column names plus every pass-through rename of them in the statement (x AS y, also through CTEs)."""
    names = {n.lower() for n in names}
    for _ in range(6):
        before = len(names)
        for proj in tree.find_all(exp.Alias):
            if isinstance(proj.this, exp.Column) and proj.this.name.lower() in names:
                names.add(proj.alias.lower())
        if len(names) == before:
            break
    return names


def amount_uses(sql: str, amount_cols: set, rate_cols: set) -> list:
    """Projection expressions that compute with a local-currency amount but never reference a rate.
    Pass-through renames are followed (claim_amt AS amt makes `amt` an amount too; currency_rate AS r makes `r` a rate)."""
    tree = parse(sql)
    amounts, rates = with_renames(tree, amount_cols), with_renames(tree, rate_cols)
    selects = list(tree.find_all(exp.Select))
    bad = []
    for sel in selects:
        for proj in sel.expressions:
            inner = proj.this if isinstance(proj, exp.Alias) else proj
            if isinstance(inner, (exp.Column, exp.Star)):
                continue
            names = {c.name.lower() for c in inner.find_all(exp.Column)}
            if names & amounts and not names & rates:
                bad.append(proj.sql(dialect="duckdb")[:120])
    return bad
