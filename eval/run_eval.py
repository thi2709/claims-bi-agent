"""Evaluation runner.

    python eval/run_eval.py                       # run the agent (agent_cmd from submission.json) on every question
    python eval/run_eval.py --only q1_last_month_count --as-of 2026-11-30
    python eval/run_eval.py --answers a.jsonl     # grade saved answers instead of calling the agent

Prints PASS/FAIL per (question, as-of) and writes eval_summary.json {"questions": N, "passed": K, ...}.
Expected answers are computed at run time from gold_sql on CLAIMS_DB, so the eval works on any database.
"""
import sys as _sys
if _sys.version_info < (3, 10):
    _sys.exit("Python 3.10+ is required (found %d.%d). See README: Setup." % _sys.version_info[:2])

import argparse, concurrent.futures as cf, json, os, shlex, subprocess, sys, tempfile, time
from pathlib import Path

import duckdb
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.compare import missing_figures  # noqa: E402


# ---------- gold ----------------------------------------------------------------------------------------------
def fill(sql, as_of):
    return sql.replace("{as_of}", as_of)


def run_sql(con, sql):
    return [list(r) for r in con.execute(sql).fetchall()]


# ---------- comparison ----------------------------------------------------------------------------------------
def grade(item, gold, answer):
    status = (answer or {}).get("status")
    if status not in item["expect_status"]:
        return False, f"status {status!r}, expected {item['expect_status']}"
    if item["compare"] == "status_only" or status != "answered":
        return True, "status ok"
    tables = answer.get("tables") or []
    if not tables or not tables[0].get("rows"):
        return False, "no table"
    missing = missing_figures(gold, tables[0]["rows"])
    if missing:
        return False, f"{len(missing)} expected figure(s) not in the first table, e.g. {[round(x, 2) for x in missing[:5]]}"
    return True, "figures ok"


# ---------- agent ---------------------------------------------------------------------------------------------
def call_agent(cmd, question, as_of, timeout=120):
    trace = tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False).name
    env = dict(os.environ, TRACE_FILE=trace)
    t0 = time.time()
    try:
        p = subprocess.run(shlex.split(cmd) + ["--question", question, "--as-of", as_of],
                           capture_output=True, text=True, timeout=timeout, env=env, cwd=ROOT)
        ans = json.loads(p.stdout)
    except subprocess.TimeoutExpired:
        ans = {"status": "timeout"}
    except Exception as e:
        ans = {"status": "error", "answer": str(e)[:200]}
    return ans, round(time.time() - t0, 1), trace


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--questions", default=str(ROOT / "eval" / "questions.yaml"))
    ap.add_argument("--only", help="comma-separated question ids")
    ap.add_argument("--as-of", help="comma-separated as-of dates (default: from the file)")
    ap.add_argument("--answers", help="JSONL of saved answers: {id, as_of, answer}")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", default=str(ROOT / "eval_summary.json"))
    a = ap.parse_args()

    spec = yaml.safe_load(open(a.questions))
    items = [q for q in spec["questions"] if not a.only or q["id"] in a.only.split(",")]
    dates = a.as_of.split(",") if a.as_of else spec["as_of"]
    db = os.environ.get("CLAIMS_DB", str(ROOT / "claims.duckdb"))
    con = duckdb.connect(db, read_only=True)

    runs = []
    for q in items:
        for d in (dates if q["compare"] != "status_only" else dates[:1]):   # status-only questions run once
            gold = run_sql(con, fill(q["gold_sql"], d)) if q.get("gold_sql") else None
            runs.append({"item": q, "as_of": d, "gold": gold})

    if a.answers:
        saved = {(x["id"], x["as_of"]): x["answer"] for x in map(json.loads, open(a.answers))}
        for r in runs:
            ans = saved.get((r["item"]["id"], r["as_of"]))
            r["ok"], r["why"] = grade(r["item"], r["gold"], ans) if ans else (False, "no saved answer")
    else:
        cmd = json.load(open(ROOT / "submission.json"))["agent_cmd"]
        with cf.ThreadPoolExecutor(a.workers) as ex:
            futs = {ex.submit(call_agent, cmd, r["item"]["question"], r["as_of"]): r for r in runs}
            for f in cf.as_completed(futs):
                r = futs[f]
                r["answer"], r["seconds"], r["trace"] = f.result()
                r["ok"], r["why"] = grade(r["item"], r["gold"], r["answer"])

    graded = [r for r in runs if r["ok"] is not None]
    for r in graded:
        print(f"{'PASS' if r['ok'] else 'FAIL'}  {r['item']['id']:32} {r['as_of']}  {r.get('seconds', ''):>5}  {r['why']}")
    passed = sum(1 for r in graded if r["ok"])
    summary = {"questions": len(graded), "passed": passed, "mode": "saved-answers" if a.answers else "agent",
               "database": os.path.basename(db),
               "failures": [{"id": r["item"]["id"], "as_of": r["as_of"], "why": r["why"]} for r in graded if not r["ok"]]}
    Path(a.out).write_text(json.dumps(summary, indent=2))
    with open(Path(a.out).with_name("eval_results.jsonl"), "w") as f:
        for r in graded:
            f.write(json.dumps({"id": r["item"]["id"], "as_of": r["as_of"], "ok": r["ok"], "why": r["why"],
                                "answer": r.get("answer"), "seconds": r.get("seconds")}, default=str) + "\n")
    print(f"\n{passed}/{len(graded)} passed  -> {a.out}")


if __name__ == "__main__":
    main()
