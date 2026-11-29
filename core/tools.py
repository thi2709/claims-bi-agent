"""The agent's tools (four to analyse, one SQL tool, two to finish), called by the Anthropic loop (agent/loop.py).

One Toolbox per question: it owns the connection, the as-of date, executed queries, profiled columns, checked
relationships, data-quality findings and the final answer. Every call and result is appended to TRACE_FILE.
"""
import bisect
import json
import numbers

from contract import to_json, trace
from core import db, invariants
from core.figures import unreported
from core.dictionary import BUSINESS_NOTES, NOT_IN_DATABASE, REFERENCES, TABLES
from core.periods import KINDS, resolve_period
from core.profiling import Findings, audit_table, check_relationship, intended_references
from core.sql_tool import Session
from core.timecheck import check_dates, load_columns

DISPLAY_ROWS = 200

_DQ_ITEM = {"type": "object", "properties": {
    "finding_id": {"type": "string"},
    "treatment": {"type": "string", "enum": sorted(invariants.TREATMENTS)},
    "how": {"type": "string", "description": "how the query handles it, or why it does not affect this answer"},
    "disclosure": {"type": "string", "description": "one sentence for the business reader if it affects the figures"}},
    "required": ["finding_id", "treatment", "how"]}

_SUPPORTING = {"type": "array", "description": "other tables you report figures from: [{\"query_id\": \"q2\", ...}]",
               "items": {"type": "object", "properties": {
                   "query_id": {"type": "string"}, "title": {"type": "string"},
                   "purpose": {"type": "string", "enum": ["alternative_reading", "context", "reconciliation"]}},
                   "required": ["query_id"]}}

TOOL_SPECS = [
    {"name": "get_schema",
     "description": "Data dictionary from the brief: tables, intended keys, intended relationships, column meaning, "
                    "semantic type, unit and nullability, business notes, and what the database does NOT contain. It describes "
                    "intent only; the data may not follow it. Call it first.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "audit",
     "description": "Data-quality audit of whole tables, as a careful analyst does on a database with no enforced keys. For each "
                    "table: duplicates at four levels (identical rows; several rows per key, e.g. versions; the same real-world "
                    "entity under several keys; references that do not resolve or joins that multiply rows), and every column "
                    "(missing, invalid or unnormalised codes, odd formats, dates after the as-of date, currencies). Also checks the "
                    "table's intended references and its codes against the lookup. Returns numbered findings to decide on "
                    "(F1, F2... with a standard treatment and full evidence) and context notes. Audit every table your answer "
                    "uses, in one call.",
     "input_schema": {"type": "object", "properties": {"tables": {"type": "array", "items": {"type": "string"}}},
                      "required": ["tables"]}},
    {"name": "check_relationship",
     "description": "Before joining: match rate (raw and after normalising types/formats), unmatched rows and values, "
                    "cardinality, and whether an inner join multiplies rows. For codes, to_table='lookup', to_column='value' "
                    "and lookup_type (e.g. 'VISIT_TYPE'). audit already checks intended references and code lookups; use this "
                    "for any other join.",
     "input_schema": {"type": "object", "properties": {
         "from_table": {"type": "string"}, "from_column": {"type": "string"},
         "to_table": {"type": "string"}, "to_column": {"type": "string"}, "lookup_type": {"type": "string"}},
         "required": ["from_table", "from_column", "to_table", "to_column"]}},
    {"name": "resolve_period",
     "description": "Exact dates relative to the as-of date: the window (start, end_exclusive, months) and the load filter. kind: "
                    "last_month | last_n_months (n) | last_quarter | last_year | last_n_days (n) | month (value YYYY-MM) | "
                    "quarter (value YYYY-Qn) | year (value YYYY) | month_to_date | quarter_to_date | year_to_date | all_time.",
     "input_schema": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": KINDS}, "n": {"type": "integer"}, "value": {"type": "string"}},
         "required": ["kind"]}},
    {"name": "run_sql",
     "description": "Run ONE read-only DuckDB SELECT on the raw tables. Returns query_id, columns, up to 200 rows. Writes, "
                    "files and diagnosis_note are rejected.",
     "input_schema": {"type": "object", "properties": {
         "sql": {"type": "string"}, "purpose": {"type": "string"}}, "required": ["sql"]}},
    {"name": "submit_answer",
     "description": "Finish with figures (answered, or clarify that shows its readings in a main table). main_table = the "
                    "query_id of your final query, which must define a CTE `base`: the analysed population, one row per "
                    "base_key value, keeping the event date. The code checks the analysis and returns every problem at once. "
                    "Every number written in answer must also be in a table (main_table or supporting_tables).",
     "input_schema": {"type": "object", "properties": {
         "status": {"type": "string", "enum": ["answered", "clarify"]},
         "answer": {"type": "string", "description": "the reply a business user reads; for clarify, your question with the readings"},
         "main_table": {"type": "object", "description": "e.g. {\"query_id\": \"q3\"}; optional columns (subset) and limit",
                        "properties": {"query_id": {"type": "string"},
                                       "columns": {"type": "array", "items": {"type": "string"}},
                                       "limit": {"type": "integer"}},
                        "required": ["query_id"]},
         "base_key": {"type": "array", "items": {"type": "string"},
                      "description": "column name(s) of base whose values are unique in base, one per row (not the columns "
                                     "of the final result), e.g. [\"claim_id\"]. Column names only."},
         "shape": {"type": "object", "description": "e.g. {\"kind\": \"top_n\", \"n\": 10}",
                   "properties": {"kind": {"type": "string", "enum": sorted(invariants.SHAPES)},
                                  "n": {"type": "integer", "description": "for top_n"},
                                  "group_by": {"type": "array", "items": {"type": "string"},
                                               "description": "optional: label columns, if not obvious"}},
                   "required": ["kind"]},
         "parts": {"type": "array", "description": "how you read the question, one entry per part; becomes the assumptions",
                   "items": {"type": "object", "properties": {
                       "part": {"type": "string", "enum": ["measure", "population", "time", "breakdown", "unit", "entity", "shape"]},
                       "value": {"type": "string"},
                       "source": {"type": "string", "enum": ["stated", "convention", "assumed", "ambiguous"]},
                       "note": {"type": "string"}},
                       "required": ["part", "value", "source"]}},
         "dq_log": {"type": "array", "description": "a decision for every finding on the tables and columns you used ([] if none)",
                    "items": _DQ_ITEM},
         "time": {"type": "object", "description": "{\"start\": ..., \"end_exclusive\": ...} as returned by resolve_period; omit "
                                                   "for all data up to the as-of date",
                  "properties": {"start": {"type": ["string", "null"]}, "end_exclusive": {"type": "string"}}},
         "unit": {"type": "string", "description": "SGD (default), another currency, or 'local'"},
         "overlapping_groups": {"type": "boolean", "description": "true when one row of base can count in several groups"},
         "supporting_tables": _SUPPORTING,
         "assumptions": {"type": "array", "items": {"type": "string"}, "description": "anything else you assumed"}},
         "required": ["status", "answer", "main_table", "base_key", "shape", "parts", "dq_log"]}},
    {"name": "submit_no_answer",
     "description": "Finish without a main table: declined (a write, or the protected diagnosis notes), unanswerable (the data "
                    "cannot answer it; offer the closest answerable question), or clarify (your question in answer). Every "
                    "number written in answer must be in a supporting table; with no figures, give none.",
     "input_schema": {"type": "object", "properties": {
         "status": {"type": "string", "enum": ["clarify", "declined", "unanswerable"]},
         "answer": {"type": "string", "description": "the reply a business user reads"},
         "supporting_tables": _SUPPORTING,
         "assumptions": {"type": "array", "items": {"type": "string"}}},
         "required": ["status", "answer"]}},
]


def _jsonable(v):
    return json.loads(to_json(v))


def _clean(f):
    return {k: v for k, v in f.items() if not k.startswith("_")}


class Toolbox:
    def __init__(self, as_of: str, question: str = ""):
        self.as_of = str(db.parse_as_of(as_of))
        self.question = question
        self.session = Session()
        self.schema = db.table_columns(self.session.con)
        self.queries = {}
        self.findings = Findings()
        self.profiled = set()
        self.audited = set()
        self.relationships = []
        self.final = None

    def call(self, name: str, args: dict) -> dict:
        args = args or {}
        trace("tool_call", name=name, args=args)
        try:
            fn = {"get_schema": self.get_schema, "audit": self.audit, "check_relationship": self.check_relationship,
                  "resolve_period": self.resolve_period, "run_sql": self.run_sql,
                  "submit_answer": self.submit_answer, "submit_no_answer": self.submit_no_answer}.get(name)
            result = fn(**args) if fn else {"error": f"unknown tool {name}"}
        except TypeError as e:
            result = {"error": f"bad arguments for {name}: {e}"}
        except Exception as e:
            result = {"error": str(e)[:500]}
        result = _jsonable(result)
        trace("tool_result", name=name, content=result)
        return result

    # ---- tools ----------------------------------------------------------------------------------------------------
    def get_schema(self) -> dict:
        tables = {}
        for t, m in TABLES.items():
            n = self.session.con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
            tables[t] = {"description": m["description"], "rows": n, "intended_key": m["intended_key"],
                         "columns": {c: {k: v for k, v in cm.items()} for c, cm in m["columns"].items()}}
        lookup_types = [r[0] for r in self.session.con.execute("SELECT DISTINCT type FROM lookup ORDER BY 1").fetchall()]
        return {"as_of": self.as_of, "tables": tables, "intended_relationships": [f"{a} -> {b}" for a, b in REFERENCES],
                "lookup_types_present": lookup_types, "business_notes": BUSINESS_NOTES, "not_in_database": NOT_IN_DATABASE}

    def audit(self, tables: list) -> dict:
        tables = [t.lower() for t in tables]
        out = {"as_of": self.as_of, "tables": {}}
        for t in tables:
            r = audit_table(self.session.con, t, self.as_of, self.findings)
            self.profiled |= {(t, c) for c in r["columns"]}
            self.audited.add(t)
            # codes checked against the lookup count as a checked relationship
            for col, info in r["columns"].items():
                if isinstance(info.get("lookup"), dict):
                    ids = [f["id"] for f in self.findings.items.values()
                           if (f["table"] == t and col in f["columns"] and f["kind"] in ("normalise", "invalid_code"))
                           or f["_key"] == ("lookup_dup", info["lookup"]["lookup_type"])]
                    self.relationships.append({"from": (t, col), "to": ("lookup", "value"), "findings": ids})
                    self.profiled |= {("lookup", "type"), ("lookup", "value"), ("lookup", "descr")}
            out["tables"][t] = r
        rels = []
        for ft, fc, tt, tc in [x for x in self._outgoing(tables)]:
            if self.relationship_for([(ft, fc), (tt, tc)]):
                continue
            rels.append(self.check_relationship(ft, fc, tt, tc))
        out["relationships"] = rels
        return out

    def _outgoing(self, tables):
        from core.dictionary import REFERENCES
        res = []
        for a, b in REFERENCES:
            (ft, fc), (tt, tc) = a.split("."), b.split(".")
            if ft in tables or tt in tables:
                res.append((ft, fc, tt, tc))
        return res

    def check_relationship(self, from_table, from_column, to_table, to_column, lookup_type=None) -> dict:
        r = check_relationship(self.session.con, from_table, from_column, to_table, to_column, self.as_of, self.findings,
                               lookup_type=lookup_type)
        ft, fc, tt, tc = from_table.lower(), from_column.lower(), to_table.lower(), to_column.lower()
        self.profiled |= {(ft, fc), (tt, tc)}
        if tt == "lookup":
            self.profiled |= {("lookup", "type"), ("lookup", "value"), ("lookup", "descr")}
        self.relationships.append({"from": (ft, fc), "to": (tt, tc), "findings": r.pop("_ids")})
        return r

    def relationship_for(self, refs):
        refs = set(refs)
        for rel in self.relationships:
            if rel["from"] in refs and rel["to"] in refs:
                return rel
        return None

    def resolve_period(self, kind: str, n: int = None, value: str = None) -> dict:
        out = resolve_period(self.as_of, kind, n=n, value=value)
        out["load_filter"] = {f"{t}.{c}": f"CAST({c} AS DATE) <= DATE '{self.as_of}'" for t, c in load_columns().items()}
        out["load_note"] = ("always applies, whatever the window: versions loaded by the as-of date (that day's load "
                            "carries yesterday's data); compare timestamps by their date, never with a bare date")
        return out

    def run_sql(self, sql: str, purpose: str = "") -> dict:
        qid = f"q{len(self.queries) + 1}"
        notes = []
        stripped = (sql or "").rstrip()
        if stripped.endswith('"') and stripped.count('"') % 2 == 1:      # a stray quote from the tool call, never valid SQL
            sql = stripped[:-1]
            notes.append("removed a stray double quote at the end of the statement")
        try:
            res = self.session.execute(sql)
        except Exception as e:
            self.queries[qid] = {"sql": sql, "ok": False}
            return {"query_id": qid, "error": str(e)[:500]}
        rows = _jsonable(res["rows"])
        self.queries[qid] = {"sql": sql, "ok": True, "columns": res["columns"], "rows": rows}
        out = {"query_id": qid, "columns": res["columns"], "rows": rows[:DISPLAY_ROWS], "row_count": len(rows)}
        if len(rows) > DISPLAY_ROWS:
            notes.append(f"only the first {DISPLAY_ROWS} rows are shown")
        if not rows:
            notes.append("no rows: check filters, names and the time window before reporting zero")
        notes += check_dates(sql, self.session.con, self.as_of)
        if notes:
            out["note"] = "; ".join(notes)
        return out

    def submit_answer(self, status, answer, main_table=None, base_key=None, shape=None, parts=None, dq_log=None,
                      time=None, unit=None, overlapping_groups=None, supporting_tables=None, assumptions=None) -> dict:
        given = {"main_table": main_table, "base_key": base_key, "shape": shape, "parts": parts, "dq_log": dq_log}
        missing = [k for k, v in given.items() if v is None or (k != "dq_log" and not v)]
        if status not in ("answered", "clarify"):
            return {"ok": False, "errors": ["submit_answer takes status answered or clarify; use submit_no_answer for "
                                            "declined or unanswerable"]}
        if missing:
            return {"ok": False, "errors": [f"submit_answer needs {missing}" + self._hint(missing)]}
        sub = {"base_key": base_key, "time": time, "shape": shape, "unit": unit, "overlapping_groups": overlapping_groups}
        return self._finish(status, answer, main_table, sub, parts, dq_log, supporting_tables, assumptions)

    def submit_no_answer(self, status, answer, supporting_tables=None, assumptions=None) -> dict:
        if status not in ("clarify", "declined", "unanswerable"):
            return {"ok": False, "errors": ["submit_no_answer takes status clarify, declined or unanswerable; an answer with "
                                            "figures goes through submit_answer"]}
        return self._finish(status, answer, None, None, None, None, supporting_tables, assumptions)

    def _hint(self, missing):
        ok = [qid for qid, q in self.queries.items() if q["ok"]]
        if "main_table" in missing and ok:
            return f"; your last successful query is {ok[-1]}: main_table = {{\"query_id\": \"{ok[-1]}\"}}"
        if "base_key" in missing and ok:
            return f"; columns of your last successful query {ok[-1]}: {self.queries[ok[-1]]['columns']}"
        return ""

    def _finish(self, status, answer, main_table, sub, parts, dq_log, supporting_tables, assumptions) -> dict:
        if not isinstance(answer, str) or not answer.strip():
            return {"ok": False, "errors": ["answer must be a non-empty string"]}
        errors, tables, sqls = [], [], []
        dq = {e["finding_id"]: e for e in dq_log or [] if isinstance(e, dict) and e.get("finding_id")}
        if main_table:
            qid = main_table.get("query_id")
            q = self.queries.get(qid)
            if not q or not q["ok"]:
                return {"ok": False, "errors": [f"main_table.query_id {qid!r} is not a successful query"]}
            cols, rows, sql = self._select(q, main_table.get("columns"), main_table.get("limit"))
            if isinstance(cols, str):
                return {"ok": False, "errors": [cols]}
            _, all_rows, _ = self._select(q, main_table.get("columns"), None)
            errors += invariants.check(self, sub, dq, q["sql"], cols, rows, self.question, all_rows=all_rows)
            tables.append({"columns": cols, "rows": rows})
            sqls.append(sql)
        for i, t in enumerate(supporting_tables or []):
            q = self.queries.get((t or {}).get("query_id"))
            if not q or not q["ok"]:
                errors.append(f"supporting_tables[{i}].query_id is not a successful query")
                continue
            tables.append({"columns": q["columns"], "rows": q["rows"]})
            sqls.append(q["sql"])
        unreported_figures = unreported(answer, tables, self.question)
        if unreported_figures:
            errors.append(f"figures in the answer text that are in no table: {unreported_figures[:10]}. Every figure you "
                          "report goes in tables: add them to main_table or a supporting table, or leave them out of the text")
        if errors:
            return {"ok": False, "errors": errors[:12]}

        generated = []
        for p in parts or []:
            if p.get("source") in ("convention", "assumed", "ambiguous"):
                generated.append(f"{str(p.get('part', '')).capitalize()}: {p.get('value')}"
                                 + (f" ({p['note']})" if p.get("note") else "")
                                 + ("" if p["source"] == "convention" else f" [{p['source']}]"))
        for e in dq.values():
            if e.get("treatment") in ("applied", "excluded"):
                text = (e.get("disclosure") or "").strip() or (e.get("how") or "").strip()
                if text:
                    generated.append(text)
        self.final = {"status": status, "answer": answer.strip(), "tables": tables,
                      "sql": [self._readable(s) for s in sqls],
                      "assumptions": list(dict.fromkeys(generated + [a for a in (assumptions or []) if isinstance(a, str)]))}
        return {"ok": True, "message": "answer accepted"}

    # ---- helpers ----------------------------------------------------------------------------------------------------
    @staticmethod
    def _select(q, columns, limit):
        cols, rows, sql = q["columns"], q["rows"], q["sql"].strip().rstrip(";")
        if columns:
            low = [c.lower() for c in cols]
            missing = [c for c in columns if c.lower() not in low]
            if missing:
                return f"main_table.columns not in the result: {missing}", None, None
            idx = [low.index(c.lower()) for c in columns]
            rows = [[r[i] for i in idx] for r in rows]
            cols = [cols[i] for i in idx]
        if limit:
            rows = rows[: int(limit)]
        if columns or limit:
            sel = ", ".join(f'"{c}"' for c in cols) if columns else "*"
            sql = f"SELECT {sel} FROM (\n{sql}\n) AS result" + (f"\nLIMIT {int(limit)}" if limit else "")
        return cols, rows, sql

    @staticmethod
    def _readable(sql):
        return "-- Runs as-is on the raw database file. CTE base = the analysed population.\n" + sql
