# Design note

## Approach
The agent is the analyst; the code is the reviewer. No pre-built views and no facts about this database in the
prompt: for each question the agent finds the tables, audits the fields it uses, treats what it finds and writes the
SQL. The code checks the analysis by executing SQL and rejects any rule break with a message saying what to fix. The
rules are about analysis, not this data (a spec of each question, six data-quality dimensions with standard
treatments, the checks below), so they carry over to a second database.

## Tools and why
| Tool | Why |
|---|---|
| `get_schema` | The data dictionary from the brief: intended keys, relationships, meaning, units. Intent, not a guarantee. |
| `audit(tables)` | Duplicates at four levels (identical rows, versions, one entity under several keys, joins that multiply rows) and every column (missing, invalid codes, future dates, currencies, code labels that form numbered families). Numbered findings, each to be decided; a duplicate-record finding comes with a ready key-to-representative mapping built from its grouping rule, so merges are the same on every run. |
| `check_relationship` | Any other join: match rate, cardinality, row multiplication. |
| `resolve_period` | Date arithmetic in code: the exact window and the load filter for the as-of date. |
| `run_sql` | One guarded SELECT, through the same guard and connection as `run_sql.py`. |
| `submit_analysis` → `write_answer` | Finish with figures, the way an analyst does: first the analysis (its required fields are exactly what the checks need, plus the assumptions), checked by code; then the answer, written from the accepted tables and assumptions. |
| `submit_no_answer` | Declined, unanswerable, or clarify without a table: status and answer only. |

## How the agent learns the business rules
`core/rules.md` (75 lines, the cached system prompt): the brief's definitions and conventions word for word, my
decisions marked [Decision], the analyst method and the output rules. A file, not retrieval: short, always needed,
cacheable. Facts about the data come from the tools. Rules that must never break are also enforced in code: a model
can misread a sentence but cannot get past a check.

## How wrong-but-plausible answers are prevented
The final query must define a CTE `base`: the population after every filter and treatment. On any query the code checks:
- **No double counting:** `base` is unique on the declared key (catches unresolved versions, duplicated lookups, fan-out joins).
- **Dates:** event dates inside the window and before the as-of date; timestamps compared only through their date (a
  bare date means midnight, which dropped the as-of day's load in a real run); load cutoff = load date <= as-of date;
  never the system clock.
- **Reconciliation and coverage:** groups add up to the same measure over `base`; no NULL labels ('Unknown' instead).
- **Units:** no local-currency amount aggregated without its exchange rate.
- **Data quality:** every table audited, every finding on a used table or column decided, no inner join that silently
  drops unmatched rows.
- **Shape:** a scalar is one row; a top N has exactly N named members, plus an optional 'Unknown' row (brief 5.2);
  a series has every period; no total rows or constant columns.
- **Reporting:** every number in the answer text is in a table (brief 7.1); figures come from executed results; the
  shown SQL runs unchanged on the raw file; the answer is written only after the analysis is accepted.

## Safety
(1) The source file is attached READ_ONLY, copied without `diagnosis_note`, and detached; external access is then
disabled and locked. (2) A sqlglot guard shared by the tool and `run_sql.py` allows one SELECT over known tables,
rejects any reference to the protected column (including filters) and file or settings functions, and fails closed.
(3) The prompt declines politely; it is not the security layer. **Production:** a database role with column grants,
a server-side statement timeout, a LIMIT wrapper and fetch cap (here 10k rows fetched, 200 shown, 30 s interrupt).

## Assumptions (what I would ask the data owner)
"As of" = today with data complete to yesterday (02:00 load cut off at the previous day): latest claim version with a
load date on or before the as-of date, visits dated before it (right cut-off? is `loaded_at` the version order?).
Status timestamps are stamped at load time. Disclosed where they matter: future-dated visits excluded (typos?);
unmatched provider or doctor = 'Unknown' (out-of-network?); provider records differing only in case or punctuation
merged (same entity?); "diagnosis" = ICD code; "rejected" = ever or still rejected (which?); no window = all data.

## Evaluation and honest results
`eval/questions.yaml`: the 10 public questions at three as-of dates (Q10 once) = 28 runs, expected answers by
hand-written SQL run on `CLAIMS_DB`. The grader checks figures only (labels are free text), so a figure under the wrong
label or an extra row would pass. `python eval/run_eval.py` writes `eval_summary.json`.

**Result (claude-haiku-5-5): 28/28, 3–47 s per question;** 19 of 28 runs needed a second finishing step, mostly to
put a number from the answer into a table. Two repeats at 2026-11-30 (on the earlier single-submit version) gave 10/10
with the same figures. These are the questions I developed against, so expect less on unseen ones. What failed on the
way, each fixed in the tools or checks rather than by tuning to a question:
- Haiku 4.5 joined back to all versions of a claim: 1,818 instead of 1,766 (blocked by the double-counting check; model changed).
- A timestamp compared with a date: 1,765 (midnight cut-off), which led to the date rules in code.
- The first full run scored 22/28: forcing a tool call had switched off the model's thinking; `tool_choice` is now default.
- A stray `"` at the end of the SQL caused 40 parse errors, mostly on Q4; the agent's tool now removes it.
- One submit tool marked fields optional that the checks required; a run dropped its main table and looped. Now
  `submit_analysis` (required fields = what the checks need), then `write_answer`.
- The SQL for a doctor merge contradicted the agent's own reasoning: 3,180 visits fell into 'Unknown'. The audit now
  hands over the merge mapping.
- "Diagnosis" was answered per code or per condition depending on the run. The audit now flags label families; the
  standard treatment is per code.

Known limits: column names and extra columns vary between runs, the figures do not.

## With another week
Questions the agent has not seen, written by someone else; run the eval across models; cache audits per database
file; column-level lineage for the unit check; a consistency check on presentation; ask the data owner the questions above.

## Models and AI usage
- **Agent model:** `claude-haiku-5-5` through the Anthropic Messages API (`ANTHROPIC_MODEL`). The tools and checks
  carry correctness, so a small fast model is enough and fits the 2-minute limit; Haiku 4.5 made the versioning
  mistake above, so I moved up one generation. Only these two models were tested, because of budget and time limits.
- **How it is used:** one tool-calling loop with the default `tool_choice`, so the model keeps its adaptive thinking;
  one 110 s deadline from start, watched only by the code (the API client does not retry on its own; the loop retries while time is left), max 25 steps; system prompt and tools cached. No temperature: current Claude models accept only the
  default sampling settings, so consistency comes from the tools and checks. No LLM judge: grading is SQL against SQL.
- **AI coding assistant:** Claude (Cowork)
