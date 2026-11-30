"""Data-quality audit along six dimensions: uniqueness, integrity, validity, consistency, completeness, timeliness.

audit_table() checks one table as a careful analyst would on a database with no enforced keys: duplicates at four
levels (row, key, entity, relationship) plus every column. Nothing here knows about claims or providers: checks are
driven by the semantic types in the data dictionary and by the data itself.

Each finding has:
  kind   what sort of problem (versions, entity_duplicates, unmatched, ...), with a standard treatment
  scope  'table' (the identity of the rows: matters whenever the table is used) or 'column' (matters when that
         column is used)
  level  'decide' (must be treated or justified in the answer) or 'info' (context, no obligation)
Findings that are fully explained by another finding (e.g. timestamps after the as-of date that only occur in rows
loaded after it) are not reported: only residual problems are.
"""
from core.dictionary import TABLES, column_meta


def q(name):
    return '"' + str(name).replace('"', '""') + '"'


def norm(expr):
    """Normalised code text: numeric codes compare as integers ('001' = 1), text trimmed and upper-cased; blank -> NULL."""
    v = f"trim(CAST({expr} AS VARCHAR))"
    return f"nullif(coalesce(CAST(try_cast({v} AS BIGINT) AS VARCHAR), upper({v})), '')"


def name_key(expr):
    return f"nullif(trim(regexp_replace(lower(CAST({expr} AS VARCHAR)), '[^a-z0-9]+', ' ', 'g')), '')"


PLACEHOLDERS = "('', '0', '-1', 'N/A', 'NA', 'NULL', 'null', 'None', 'none', 'n/a', '-')"

TREAT = {
    "exact_duplicates": "keep one copy of identical rows",
    "versions": "keep the latest version per key as of the as-of date (rows loaded after it are ignored)",
    "conflicting_duplicates": "same key with different content and no version column: disclose; clarify if it changes the answer",
    "entity_duplicates": "the same real-world entity under several keys: when the answer counts, groups or ranks this "
                         "entity, use the mapping in the evidence (built from the grouping rule) as shown there; otherwise "
                         "it does not change the answer (not_applicable)",
    "label_families": "report at the level the data defines (the stored code), labelled with its full description; "
                      "combine a family (with the mapping in the evidence) only if the question asks for it",
    "homonyms": "identical or similar names with different attributes are probably different entities: keep them separate",
    "unmatched": "LEFT JOIN and label unmatched rows 'Unknown' (never drop them silently)",
    "fanout": "make the target unique on the join key (deduplicate or aggregate) BEFORE joining, or count DISTINCT",
    "normalise": "compare normalised codes (numeric codes as integers, text trimmed and upper-cased)",
    "invalid_code": "label rows whose code is not in the lookup 'Unknown'",
    "placeholder": "placeholder values (blank, 0, N/A...) are missing references: they resolve to 'Unknown'",
    "missing": "exclude the rows from measures that need the value, and disclose",
    "future": "exclude rows dated on or after the as-of date (the data is complete up to the day before), and disclose",
    "status_after_load": "a status cannot be known before its row was loaded: disclose and treat the status as not set",
    "late_load": "ignore rows loaded after the as-of date (the data as known that day)",
    "currency": "convert each amount with its own rate before aggregating (local / rate = SGD)",
    "format": "normalise the format (trim, upper-case) before grouping or matching",
}


def _one(con, sql, params=None):
    return con.execute(sql, params or []).fetchone()


def _all(con, sql, params=None):
    return con.execute(sql, params or []).fetchall()


class Findings:
    def __init__(self):
        self.items = {}

    def add(self, table, columns, dimension, kind, message, count=None, share=None, examples=None,
            scope="column", level="decide", evidence=None, key=None):
        key = key or (table, tuple(columns), kind)
        for f in self.items.values():
            if f["_key"] == key:
                return f
        fid = f"F{len(self.items) + 1}"
        f = {"id": fid, "table": table, "columns": list(columns), "dimension": dimension, "kind": kind,
             "scope": scope, "level": level, "message": message, "standard_treatment": TREAT.get(kind), "_key": key}
        if count is not None:
            f["count"] = int(count)
        if share is not None:
            f["share"] = round(float(share), 4)
        if examples:
            f["examples"] = examples
        if evidence:
            f["evidence"] = evidence
        self.items[fid] = f
        return f


def table_columns(con, table):
    return {r[0].lower(): r[1] for r in _all(con, "SELECT column_name, data_type FROM duckdb_columns() WHERE table_name = ? ORDER BY column_index", [table])}


def _cols_of_type(table, actual, t):
    return [c for c in actual if column_meta(table, c).get("type") == t]


# ---------------------------------------------------------------------------------------------------------------------
def audit_table(con, table: str, as_of: str, F: Findings) -> dict:
    table = table.lower()
    actual = table_columns(con, table)
    if not actual:
        raise ValueError(f"unknown table {table}")
    n = _one(con, f"SELECT count(*) FROM {q(table)}")[0]
    meta = TABLES.get(table, {})
    out = {"table": table, "rows": n, "description": meta.get("description"), "intended_key": meta.get("intended_key"),
           "identity": {}, "columns": {}}
    found = []

    # level 1: row duplicates
    allc = ", ".join(q(c) for c in actual)
    exact = n - _one(con, f"SELECT count(*) FROM (SELECT DISTINCT {allc} FROM {q(table)})")[0]
    out["identity"]["exact_duplicate_rows"] = exact
    if exact:
        found.append(F.add(table, list(actual), "uniqueness", "exact_duplicates",
                           f"{exact} rows of {table} are exact copies of another row", exact, exact / max(n, 1), scope="table"))

    # level 2: key duplicates (versions or conflicts)
    ikey = meta.get("intended_key")
    loads = _cols_of_type(table, actual, "load_timestamp")
    if ikey and all(g in actual for g in ikey):
        k = ", ".join(q(g) for g in ikey)
        distinct = _one(con, f"SELECT count(*) FROM (SELECT DISTINCT {k} FROM {q(table)})")[0]
        dup_keys = _one(con, f"SELECT count(*) FROM (SELECT {k} FROM {q(table)} GROUP BY ALL HAVING count(*) > 1)")[0]
        out["identity"].update(key=ikey, distinct_keys=distinct, keys_with_several_rows=dup_keys)
        if dup_keys:
            if loads:
                lc = q(loads[0])
                versions = _one(con, f"SELECT count(*) FROM (SELECT {k} FROM {q(table)} GROUP BY ALL HAVING count(DISTINCT {lc}) > 1)")[0]
                ties = dup_keys - versions
                found.append(F.add(table, ikey, "uniqueness", "versions",
                                   f"{dup_keys} keys have several rows: versions loaded at different {loads[0]}"
                                   + (f" ({ties} keys have rows with the same {loads[0]}: ambiguous latest)" if ties else ""),
                                   dup_keys, (n - distinct) / max(n, 1), scope="table"))
            else:
                conflicting = _one(con, f"SELECT count(*) FROM (SELECT {k} FROM (SELECT DISTINCT {allc} FROM {q(table)}) GROUP BY ALL HAVING count(*) > 1)")[0]
                if conflicting:
                    ex = [list(r) for r in _all(con, f"SELECT {k}, count(*) FROM (SELECT DISTINCT {allc} FROM {q(table)}) GROUP BY ALL HAVING count(*) > 1 LIMIT 5")]
                    found.append(F.add(table, ikey, "uniqueness", "conflicting_duplicates",
                                       f"{conflicting} keys have several rows with different content", conflicting,
                                       examples=ex, scope="table"))

    # level 3: entity duplicates (the same real-world thing under several keys)
    keycols = _cols_of_type(table, actual, "key")
    if len(keycols) == 1:
        found += _entity_duplicates(con, table, keycols[0], actual, F, out)
        found += _label_families(con, table, keycols[0], actual, F)

    # columns
    for col, dtype in actual.items():
        info, fs = _column(con, table, col, dtype, n, as_of, F, actual)
        out["columns"][col] = info
        found += fs

    out["findings"] = [_public(f) for f in _unique(found) if f["level"] == "decide"]
    out["info"] = [_public(f) for f in _unique(found) if f["level"] == "info"]
    return out


def _unique(fs):
    seen, res = set(), []
    for f in fs:
        if f["id"] not in seen:
            seen.add(f["id"])
            res.append(f)
    return res


def _public(f):
    return {k: v for k, v in f.items() if not k.startswith("_") and v is not None}


def _mapping(table, key, group_sql):
    """Ready SQL from the grouping rule: every original key with its representative (the lowest key of its group;
    itself when it has no duplicate). The agent uses it as given, so the merge is the same on every run and no key is
    dropped. group_sql returns (k, rep) for the duplicate groups, with k the grouping expression `_k`."""
    rep = f"representative_{key}"
    sql = (f"SELECT t.{q(key)}, coalesce(g.rep, t.{q(key)}) AS {rep} FROM (SELECT *, {{k}} AS _k FROM {q(table)}) t "
           f"LEFT JOIN ({group_sql}) g ON g.k = t._k")
    use = (f"Add it as a CTE, join the rows that refer to {table} on the original {key} (compare as text if the types "
           f"differ), then count, group or rank by {rep}. Every original {key} stays in the mapping, so no row loses its match.")
    return sql, use


def _map_evidence(table, key, k_expr, group_sql):
    sql, use = _mapping(table, key, group_sql)
    return {"mapping_sql": sql.replace("{k}", k_expr), "how_to_use": use}


def _entity_duplicates(con, table, key, actual, F, out):
    names = _cols_of_type(table, actual, "name")
    attrs = [c for c in actual if c != key and c not in names
             and column_meta(table, c).get("type") not in ("load_timestamp",)]
    fs = []
    if names:
        nm = names[0]
        nk = name_key(q(nm))
        same_attrs = " AND ".join(f"count(DISTINCT {q(a)}) <= 1" for a in attrs) or "TRUE"
        groups = _all(con, f"""SELECT list({q(key)} ORDER BY {q(key)}), list(DISTINCT {q(nm)}), ({same_attrs}),
                    {', '.join(f'list(DISTINCT {q(a)})' for a in attrs) or 'NULL'}
                    FROM {q(table)} WHERE {nk} IS NOT NULL GROUP BY {nk} HAVING count(DISTINCT {q(key)}) > 1""")
        strong = [g for g in groups if g[2] and len(g[1]) > 1]                 # names differ only by case/punctuation
        weak = [g for g in groups if not (g[2] and len(g[1]) > 1)]
        rule = (f"same {nm} after lower-casing and replacing non-alphanumeric characters with spaces "
                f"(lower(trim(regexp_replace({nm}, '[^A-Za-z0-9]+', ' ', 'g')))), and identical {', '.join(attrs) or 'other columns'}")
        out["identity"]["entity_duplicate_groups"] = len(strong)
        if strong:
            n_extra = sum(len(g[0]) - 1 for g in strong)
            fs.append(F.add(table, [key, nm], "consistency", "entity_duplicates",
                            f"{len(strong)} entities are stored under several {key}s ({n_extra} extra records): "
                            f"their {nm}s differ only by case/punctuation and all other attributes are identical",
                            n_extra, scope="table",
                            evidence={"grouping_rule": rule,
                                      "groups": [{key + "s": g[0], nm + "s": g[1]} for g in strong[:25]],
                                      **_map_evidence(table, key, nk, f"SELECT {nk} AS k, min({q(key)}) AS rep FROM {q(table)} "
                                                      f"WHERE {nk} IS NOT NULL GROUP BY 1 HAVING count(DISTINCT {q(key)}) > 1 "
                                                      f"AND count(DISTINCT {q(nm)}) > 1 AND {same_attrs}")}))
        if weak:
            fs.append(F.add(table, [key, nm], "consistency", "homonyms",
                            f"{len(weak)} {nm}s are shared by several {key}s whose attributes differ: probably different entities",
                            len(weak), scope="table", level="info",
                            examples=[{key + "s": g[0], nm + "s": g[1]} for g in weak[:5]]))
    elif attrs:
        cols = ", ".join(q(a) for a in attrs)
        groups = _all(con, f"SELECT list({q(key)} ORDER BY {q(key)}) FROM {q(table)} GROUP BY {cols} HAVING count(DISTINCT {q(key)}) > 1")
        out["identity"]["entity_duplicate_groups"] = len(groups)
        if groups:
            fs.append(F.add(table, [key], "consistency", "entity_duplicates",
                            f"{len(groups)} groups of different {key}s have exactly the same content in every other column",
                            len(groups), scope="table",
                            evidence={"grouping_rule": f"identical {', '.join(attrs)}", "groups": [g[0] for g in groups[:25]],
                                      **_map_evidence(table, key, f"({cols})", f"SELECT ({cols}) AS k, min({q(key)}) AS rep "
                                                      f"FROM {q(table)} GROUP BY 1 HAVING count(DISTINCT {q(key)}) > 1")}))
    return fs


def _label_families(con, table, key, actual, F):
    """Codes whose descriptions are the same apart from a trailing numbered qualifier ('X - variant 3'): two levels to
    report at. Description columns of code tables only; entity names ('Clinic 1', 'Clinic 2') are different things."""
    fs = []
    for col in [c for c in actual if column_meta(table, c).get("meaning") == "description"]:
        fam = f"trim(regexp_replace(CAST({q(col)} AS VARCHAR), '[ (,-]+[A-Za-z]*[ ]*[0-9]+[)]?[ ]*$', ''))"
        n = _one(con, f"SELECT count(*) FROM (SELECT lower({fam}) FROM {q(table)} GROUP BY 1 "
                      f"HAVING count(DISTINCT lower({q(col)})) > 1)")[0]
        if n:
            fs.append(F.add(table, [col], "consistency", "label_families",
                            f"{n} families of {key}s share a {col} apart from a trailing number (e.g. '... - variant 2'): "
                            f"the data can be reported per {key} or per family", n, scope="column",
                            evidence={"family_mapping_sql": f"SELECT {q(key)}, {fam} AS family FROM {q(table)}"}))
    return fs


def _column(con, table, col, dtype, n, as_of, F, actual):
    m = column_meta(table, col)
    st = m.get("type", "text")
    c = q(col)
    is_text = "VARCHAR" in dtype.upper()
    nulls, distinct = _one(con, f"SELECT count(*) FILTER (WHERE {c} IS NULL), count(DISTINCT {c}) FROM {q(table)}")
    info = {"type": dtype, "semantic": st, "nulls": nulls, "distinct": distinct}
    if m.get("meaning"):
        info["meaning"] = m["meaning"]
    if st in ("event_date", "timestamp", "load_timestamp", "amount", "rate", "quantity") or (not is_text and st != "key"):
        info["min"], info["max"] = _one(con, f"SELECT min({c}), max({c}) FROM {q(table)}")
    if distinct <= 12 or st in ("code", "currency"):
        info["values"] = [[v, k] for v, k in _all(con, f"SELECT {c}, count(*) FROM {q(table)} GROUP BY 1 ORDER BY 2 DESC LIMIT 12")]
    fs = []
    loads = _cols_of_type(table, actual, "load_timestamp")

    # completeness
    if nulls and not m.get("nullable") and st != "ref":
        fs.append(F.add(table, [col], "completeness", "missing", f"{nulls} rows have no {col}", nulls, nulls / max(n, 1)))
    if is_text and st not in ("ref",):
        blank = _one(con, f"SELECT count(*) FROM {q(table)} WHERE trim({c}) = ''")[0]
        if blank:
            fs.append(F.add(table, [col], "completeness", "missing", f"{blank} rows have a blank {col}", blank, blank / max(n, 1)))
    if st in ("amount", "rate", "quantity"):
        bad = _one(con, f"SELECT count(*) FROM {q(table)} WHERE {c} <= 0 OR {c} IS NULL")[0]
        if bad:
            fs.append(F.add(table, [col], "completeness", "missing", f"{bad} rows have {col} missing, zero or negative",
                            bad, bad / max(n, 1)))

    # references: placeholders and resolution (the relationship check reports unmatched rows; placeholders are folded in)
    if st == "ref":
        ph = _all(con, f"SELECT CAST({c} AS VARCHAR), count(*) FROM {q(table)} WHERE {c} IS NULL OR trim(CAST({c} AS VARCHAR)) IN {PLACEHOLDERS} GROUP BY 1 ORDER BY 2 DESC")
        if ph:
            info["placeholders"] = [[v, k] for v, k in ph]

    # codes against the lookup
    if st == "code":
        v, vf = _code_validity(con, table, col, m.get("lookup"), F)
        info["lookup"] = v
        fs += vf

    # format of short text values
    if st == "text" and is_text and 1 < distinct <= 500 and table != "lookup":
        pats = _all(con, f"""SELECT p, count(*) k FROM (SELECT regexp_replace(regexp_replace(regexp_replace({c}, '[A-Z]', 'A', 'g'),
                     '[a-z]', 'a', 'g'), '[0-9]', '9', 'g') p FROM {q(table)} WHERE {c} IS NOT NULL) GROUP BY 1 ORDER BY k DESC""")
        if len(pats) > 1:
            minority = sum(k for _, k in pats[1:])
            if minority / max(n, 1) < 0.05:
                ex = [list(r) for r in _all(con, f"""SELECT {c}, count(*) FROM {q(table)} WHERE regexp_replace(regexp_replace(regexp_replace({c},
                       '[A-Z]', 'A', 'g'), '[a-z]', 'a', 'g'), '[0-9]', '9', 'g') <> ? GROUP BY 1 ORDER BY 2 DESC LIMIT 10""", [pats[0][0]])]
                fs.append(F.add(table, [col], "validity", "format", f"{minority} rows deviate from the usual format "
                                f"'{pats[0][0]}' of {col}", minority, minority / max(n, 1), examples=ex))

    # timeliness
    if st == "timestamp" and loads:
        # status timestamps: known once their row is loaded; only a timestamp later than its own load is suspicious
        bad = _one(con, f"SELECT count(*) FROM {q(table)} WHERE {c} > {q(loads[0])}")[0]
        same = _one(con, f"SELECT count(*) FROM {q(table)} WHERE {c} = {q(loads[0])}")[0]
        info["vs_load_time"] = f"{same} of {nulls and n - nulls or n} set values equal {loads[0]}; {bad} are later than it"
        if bad:
            fs.append(F.add(table, [col], "timeliness", "status_after_load", f"{bad} rows have {col} later than their own "
                            f"{loads[0]}", bad, bad / max(n, 1)))
    elif st in ("event_date", "timestamp", "load_timestamp"):
        # loads on the as-of date are cut off at the previous day (T-1); dates on or after it have not happened yet
        after = f"CAST({c} AS DATE) > DATE '{as_of}'" if st == "load_timestamp" else f"CAST({c} AS DATE) >= DATE '{as_of}'"
        total = _one(con, f"SELECT count(*) FROM {q(table)} WHERE {after}")[0]
        if total:
            residual_filter, explained_by = after, []
            if st != "load_timestamp" and loads:
                residual_filter += f" AND CAST({q(loads[0])} AS DATE) <= DATE '{as_of}'"
                explained_by.append("rows loaded after the as-of date")
            residual = _one(con, f"SELECT count(*) FROM {q(table)} WHERE {residual_filter}")[0]
            kind = "late_load" if st == "load_timestamp" else "future"
            when = "after" if st == "load_timestamp" else "on or after"
            if residual:
                fs.append(F.add(table, [col], "timeliness", kind, f"{residual} rows have {col} {when} the as-of date {as_of}"
                                + (f" (beyond the {total - residual} explained by {' and '.join(explained_by)})" if total > residual else ""),
                                residual, residual / max(n, 1)))
            else:
                info["after_as_of"] = f"{total} rows, all explained by {' and '.join(explained_by)}"

    # units
    if st == "amount":
        cur = m.get("currency", "")
        if cur and "." not in cur and cur in actual:
            cs = _all(con, f"SELECT {q(cur)}, count(*) FROM {q(table)} GROUP BY 1 ORDER BY 2 DESC")
            info["currencies"] = [[k, v] for k, v in cs]
            if len(cs) > 1:
                fs.append(F.add(table, [col], "validity", "currency", f"{col} mixes {len(cs)} currencies; rate column: {m.get('rate')}",
                                len(cs), level="info"))
        elif cur:
            info["currency"] = f"from {cur}, rate {m.get('rate')}"
    if st == "rate" and "currency_code" in actual:
        info["by_currency"] = [list(r) for r in _all(con, f"SELECT currency_code, min({c}), max({c}) FROM {q(table)} GROUP BY 1 ORDER BY 1")]
    return info, fs


def _code_validity(con, table, col, lookup_type, F):
    c = q(col)
    types = [r[0] for r in _all(con, "SELECT DISTINCT upper(trim(type)) FROM lookup")]
    scores = []
    for t in types:
        raw, normed = _one(con, f"""SELECT
            count(*) FILTER (WHERE CAST(x.{c} AS VARCHAR) IN (SELECT value FROM lookup WHERE upper(trim(type)) = ?)),
            count(*) FILTER (WHERE {norm('x.' + c)} IN (SELECT {norm('value')} FROM lookup WHERE upper(trim(type)) = ?))
            FROM {q(table)} x WHERE x.{c} IS NOT NULL""", [t, t])
        scores.append((t, raw, normed))
    nonnull = _one(con, f"SELECT count(*) FROM {q(table)} WHERE {c} IS NOT NULL")[0]
    chosen = next((s for s in scores if s[0] == (lookup_type or "").upper()), None) or max(scores, key=lambda s: s[2], default=None)
    if not chosen:
        return "no lookup types", []
    t, raw, normed = chosen
    lk_rows, lk_keys = _one(con, f"SELECT count(*), count(DISTINCT {norm('value')}) FROM lookup WHERE upper(trim(type)) = ?", [t])
    summary = {"lookup_type": t, "chosen_by": "brief" if lookup_type else "best match", "rows_with_code": nonnull,
               "match_as_stored": raw, "match_after_normalising": normed}
    fs = []
    if normed > raw:
        fs.append(F.add(table, [col], "validity", "normalise", f"{normed - raw} rows match lookup type {t} only after normalising "
                        f"the code (e.g. 1 vs '001')", normed - raw, (normed - raw) / max(nonnull, 1), key=("normalise", table, col)))
    if nonnull - normed:
        ex = _all(con, f"""SELECT CAST({c} AS VARCHAR), count(*) FROM {q(table)} x WHERE {c} IS NOT NULL AND {norm('x.' + c)}
                   NOT IN (SELECT {norm('value')} FROM lookup WHERE upper(trim(type)) = ? AND value IS NOT NULL) GROUP BY 1 ORDER BY 2 DESC""", [t])
        fs.append(F.add(table, [col], "validity", "invalid_code", f"{nonnull - normed} rows have codes not in lookup type {t}",
                        nonnull - normed, (nonnull - normed) / max(nonnull, 1), examples=[[v, k] for v, k in ex]))
    if lk_rows > lk_keys:
        fs.append(F.add("lookup", ["type", "value"], "uniqueness", "fanout", f"lookup type {t} has {lk_rows} rows for {lk_keys} codes: "
                        f"joining it multiplies rows", lk_rows - lk_keys, scope="table", key=("lookup_dup", t)))
    return summary, fs


# ---------------------------------------------------------------------------------------------------------------------
def check_relationship(con, from_table, from_col, to_table, to_col, as_of, F, lookup_type=None) -> dict:
    ft, fc, tt, tc = from_table.lower(), from_col.lower(), to_table.lower(), to_col.lower()
    tgt = f"(SELECT * FROM {q(tt)}" + (f" WHERE upper(trim(type)) = '{lookup_type.upper()}')" if lookup_type else ")")
    fe, te = f"f.{q(fc)}", f"t.{q(tc)}"
    n_from = _one(con, f"SELECT count(*) FROM {q(ft)}")[0]
    raw_match = _one(con, f"SELECT count(*) FROM {q(ft)} f WHERE CAST({fe} AS VARCHAR) IN (SELECT CAST({tc} AS VARCHAR) FROM {tgt})")[0]
    norm_match = _one(con, f"SELECT count(*) FROM {q(ft)} f WHERE {norm(fe)} IN (SELECT {norm(tc)} FROM {tgt} WHERE {tc} IS NOT NULL)")[0]
    tgt_rows, tgt_keys = _one(con, f"SELECT count(*), count(DISTINCT {norm(tc)}) FROM {tgt}")
    join_rows = _one(con, f"SELECT count(*) FROM {q(ft)} f JOIN {tgt} t ON {norm(fe)} = {norm(te)}")[0]
    from_keys = _one(con, f"SELECT count(DISTINCT {norm(fc)}) FROM {q(ft)}")[0]
    unmatched = n_from - norm_match
    res = {"from": f"{ft}.{fc}", "to": f"{tt}.{tc}" + (f" (type {lookup_type})" if lookup_type else ""),
           "from_rows": n_from, "matched_as_stored": raw_match, "matched_after_normalising": norm_match,
           "unmatched_rows": unmatched, "target_rows": tgt_rows, "target_distinct_keys": tgt_keys,
           "cardinality": ("many" if from_keys < n_from else "one") + "-to-" + ("many" if tgt_rows > tgt_keys else "one"),
           "inner_join_rows": join_rows}
    fs = []
    same_cause = lookup_type and next((f for f in F.items.values() if f["table"] == ft and f["columns"] == [fc]
                                       and f["kind"] == "invalid_code"), None)
    if unmatched and same_cause:
        res["note"] = f"unmatched rows are the invalid codes already reported as {same_cause['id']}"
    elif unmatched:
        ex = _all(con, f"""SELECT CAST({fe} AS VARCHAR), count(*) FROM {q(ft)} f WHERE {norm(fe)} IS NULL OR {norm(fe)} NOT IN
                   (SELECT {norm(tc)} FROM {tgt} WHERE {tc} IS NOT NULL) GROUP BY 1 ORDER BY 2 DESC LIMIT 8""")
        fs.append(F.add(ft, [fc], "integrity", "unmatched", f"{unmatched} of {n_from} {ft} rows ({unmatched / max(n_from, 1):.1%}) have no "
                        f"matching {tt}.{tc} (placeholders and missing references included)", unmatched, unmatched / max(n_from, 1),
                        examples=[[v, k] for v, k in ex], key=("unmatched", ft, fc, tt)))
    if norm_match > raw_match:
        fs.append(F.add(ft, [fc], "validity", "normalise", f"{norm_match - raw_match} rows match {tt}.{tc} only after normalising "
                        f"(types or formats differ)", norm_match - raw_match, key=("normalise", ft, fc)))
    known = None
    if tgt_rows > tgt_keys and not lookup_type:          # same root cause as the target's own key duplicates?
        known = next((f for f in F.items.values() if f["table"] == tt and f["columns"] == [tc]
                      and f["kind"] in ("versions", "conflicting_duplicates", "exact_duplicates")), None)
        if known:
            res["note"] = (f"{tt}.{tc} is not unique ({tgt_rows} rows for {tgt_keys} keys; see {known['id']}): resolve it "
                           f"before joining, or the join returns {join_rows} rows for {norm_match} matched {ft} rows")
    if tgt_rows > tgt_keys and not known:
        fs.append(F.add(tt, [tc] if not lookup_type else ["type", "value"], "uniqueness", "fanout",
                        f"{tt}.{tc} is not unique ({tgt_rows} rows for {tgt_keys} keys): an inner join returns {join_rows} rows "
                        f"for {norm_match} matched {ft} rows", tgt_rows - tgt_keys, scope="table",
                        key=("lookup_dup", lookup_type.upper()) if lookup_type else ("fanout", tt, tc)))
    res["findings"] = [_public(f) for f in fs if f["level"] == "decide"]
    res["_ids"] = [f["id"] for f in fs]
    return res
