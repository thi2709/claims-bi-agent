# Claims BI agent

An LLM agent that answers business questions about health-insurance claims in a DuckDB database and returns
a number or table, the SQL it ran, and its assumptions. Design notes: [DESIGN.md](DESIGN.md).

## Setup (about 2 minutes)

**Provider: Anthropic (Claude API).** Model `claude-haiku-5-5` by default (override with `ANTHROPIC_MODEL`). The
settings are environment variables listed in `.env.example`: `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, optional
`ANTHROPIC_BASE_URL`, plus `CLAIMS_DB` and `TRACE_FILE`.

Requires **Python 3.10+** (duckdb 1.5 and anthropic need it). macOS's built-in `python3` is 3.9: use
`uv venv --python 3.12 .venv` or a Homebrew/python.org Python instead.

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                           # set ANTHROPIC_API_KEY (and ANTHROPIC_MODEL if you want another model)
set -a; source .env; set +a
export CLAIMS_DB=/path/to/claims.duckdb
```

## The two contract commands

```bash
python run_agent.py --question "How many approved claims were there last month?" --as-of 2026-11-30
python run_sql.py --sql "SELECT count(*) AS n FROM claim"
python check_contract.py --db "$CLAIMS_DB"
```

`run_agent.py` prints one JSON object (status, answer, tables, sql, assumptions) and
appends every tool call and result to `$TRACE_FILE`. `run_sql.py` goes through the same guard and connection as the
agent's SQL tool.

## Evaluation

```bash
python eval/run_eval.py                 # runs the agent on every question x as-of date -> eval_summary.json
python eval/run_eval.py --only q1_last_month_count --as-of 2026-11-30
```

Expected answers are computed at run time from hand-written SQL on the raw tables (`eval/questions.yaml`), so the
eval works on any database and as-of date. The grader checks figures: every expected number must appear in the
answer's first table; labels and layout are free.

## Layout

```
run_agent.py, run_sql.py, check_contract.py, contract.py, submission.json   contract
agent/loop.py         Anthropic tool-calling loop
agent/prompt.py       system prompt = core/rules.md
core/db.py            connection (copy without the note)   core/dictionary.py    data dictionary from the brief
core/profiling.py     six-dimension profiling              core/invariants.py    checks run at submit
core/sqlscan.py       static analysis of the SQL           core/tools.py         the agent's tools
core/guard.py         SQL guard                            core/sql_tool.py      the single SQL entry point
core/periods.py       time windows                         core/rules.md         method + definitions (prompt)
core/timecheck.py     date rules (by date, load cutoff)    core/figures.py       every figure in a table (brief 7.1)
core/compare.py       figure comparison for the grader
eval/                 questions and runner
```
