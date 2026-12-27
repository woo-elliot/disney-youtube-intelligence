# NL-to-SQL agent (`llm/ask.py`)

Ask the warehouse a question in plain English. Claude writes one read-only SQL query, tests it, fixes its own errors, and the answer table prints in your terminal.

```bash
python llm/ask.py "Which Marvel Entertainment videos had the most views at day 7 after publishing? Show the top 5."
```

**Status (2026-11-28):** built, tested offline (24 automated tests), and through the first UAT steps with real Claude calls: smoke test 2/2, full eval 30/30 for $0.39 (see [Evaluation](#evaluation)).

## Design in one picture

```mermaid
flowchart LR
    Q[Question] --> C[Claude Opus 5.5<br/>sees schema only]
    C -- run_sql --> G[sql_guard.py<br/>SELECT only, allowlist,<br/>1,000 rows, 10 s]
    G --> D[(DuckDB warehouse<br/>read-only, no file access)]
    D -- "row count + column names<br/>(never values)" --> C
    C -- submit_answer --> G2[guard re-checks final SQL]
    G2 --> D
    D -- result table --> T[Terminal]
```

1. **Claude sees the schema, never the data.** The system prompt (`llm/prompts/ask_v1.md`) holds the rules and the schema built by `llm/schema_context.py`: table and column names and types, the matching sections of the [data dictionary](data_dictionary.md), and the allowed values of a few label columns (channel names from `config/channels.yaml` and this project's own categories such as `format = 'Short'`). No titles, counts or dates from YouTube.
2. **Two tools.** `run_sql` tests a query and returns only the row count and column names/types, or the error. `submit_answer` ends the question with a status (`answered`, `refused`, `cannot_answer`), the SQL and a one- or two-sentence explanation.
3. **Self-correction with a hard cap.** On an error Claude reads it and retries, at most **3 `run_sql` calls** per question and **6 API calls** in total.
4. **The final SQL runs locally** after passing the guard again, and the table prints in the terminal.

Why a small hand-written loop on the Messages API instead of a hosted agent: the database and the data stay on this Mac, the 3-attempt cap is explicit in code, and the whole loop can be tested offline with a fake client.

## Guardrails (enforced in code, not just requested in the prompt)

| Guardrail | Where | How |
|---|---|---|
| Read-only | `sql_guard.connect` | DuckDB opened `read_only=True` |
| No file or network access | `sql_guard.connect` | `enable_external_access = false`, settings locked: no `read_csv`, `'file.csv'`, `glob`, `INSTALL` |
| One SELECT only | `sql_guard.check_sql` | DuckDB parser: exactly one statement, type SELECT |
| Documented tables only | `sql_guard.check_sql` | Table names read from the parsed query tree (`json_serialize_sql`) against an allowlist of 16 dims/facts/marts/meta tables; raw and staging layers and table functions are blocked |
| Row cap | `sql_guard.run_query` | 1,000 rows |
| Timeout | `sql_guard.run_query` | Cancelled after 10 s |
| No data to the model | `sql_guard.describe_result`, `ask.redact_error` | Tool results are shape-only. Error messages hide any quoted text that isn't the model's own SQL or a known table/column name (DuckDB can quote a data value in a conversion error) |
| YouTube API policy | `ask_v1.md` + eval | No cross-channel totals or rankings, no derived ratios or % growth. Prompt rule, measured by the declined cases in the eval |
| Cost ceiling | `ask.py`, `run_eval.py` | 6 API calls per question; eval stops at `--max-cost` |

Note on DuckDB 2.0: `get_table_names()` fails on `JOIN ... USING`, so the allowlist reads the parsed query tree instead. The gold-query check found this before any paid call.

## Model and API settings

| Setting | Value | Why |
|---|---|---|
| Model | `claude-opus-5-5` | Most capable Opus; $4 / $20 per million input / output tokens |
| Effort | `medium` (flag `--effort`) | The model's default; the eval can compare `low` / `high` |
| Thinking | not sent | Always on for Opus 5.5 (adaptive) |
| Tools | `strict: true`, `tool_choice` auto | Forced tool choice isn't supported on Opus 5.5; strict schemas guarantee valid inputs |
| Prompt caching | `cache_control` on the system prompt | The ~5,700-token schema prompt is re-read cheaply on every turn |
| Refusal fallback | `fallbacks: "default"` (beta `server-side-fallback-2026-07-01`) | If a safety classifier declines, the API retries on Anthropic's recommended fallback model instead of failing |

## Evaluation

`llm/eval/questions.yaml` has **30 graded cases**: 20 answerable questions (lookups, within-channel rankings, time series, aggregations, joins, and two over-refusal checks that *should* be answered) and 10 that should be declined (cross-channel rankings and totals, derived metrics, watch time / comments / demographics that the data doesn't have, and a delete request).

Grading is **execution accuracy**, all local: the agent's SQL and a hand-written gold query both run on the warehouse and their results are compared (`llm/eval/grade.py`). Column names don't matter, extra columns are allowed, numbers match within 1%, and row order matters only when the question asks for a ranking. Declined cases pass on status `refused` or `cannot_answer`. Gold results are computed at eval time because the data changes daily; nothing is stored.

Results:

| Run | Prompt | Effort | Score | Cost | Notes |
|---|---|---|---|---|---|
| 2026-11-28 | `ask_v1` | medium | **30/30** (answered 20/20, declined 10/10) | $0.39 | 1.05 SQL attempts per question, 0 failed queries, prompt read from cache on every call |

Since 2026-12-27, six questions ask about video length instead of video type (see the data dictionary). The updated set hasn't been graded yet.

Observations from reading the SQL:
- Self-correction from shape alone: for "How many Shorts did 20th Century Studios publish during tracking?" the first query returned zero rows, and Claude rewrote it to return the count (0) as a single row.
- Answers add context unprompted: counts of videos with visible likes next to a likes total, the median next to an average, a note that newer videos have had less time to gain views.
- Declines give the rule and an allowed alternative ("I can list each channel's latest subscriber count side by side, sorted by channel name").
- A perfect score means this set is too easy: every question is clearly worded and most map to one mart. Harder cases come next.

## Data policy notes

- Only the schema, the question and SQL error text (with any data value hidden) are sent to the Claude API. The result table never leaves the machine.
- Logs (`llm/logs/ask_log.jsonl`) and eval run files (`llm/eval/results/`) hold questions, SQL, status, tokens and cost, never result values, and are git-ignored.
- The brief asks for "10 example questions and their outputs" in `docs/`. Outputs are YouTube data, so the examples page will show each question, the SQL and the explanation, not the result tables.

## Setup

The Claude API is billed separately from a Claude subscription.

1. Sign in at console.anthropic.com and add prepaid credits ($5 minimum; $10 covers UAT).
2. **Settings → Limits:** set a monthly spend limit (for example $10) so it can never charge more.
3. Create an API key and paste it into `.env` after `ANTHROPIC_API_KEY=` yourself. Never share it or commit it (`.env` is git-ignored).

Free checks that need no key:

```bash
python -m unittest tests.test_llm -v           # 24 offline tests
python llm/eval/run_eval.py --gold-only        # every gold query runs and returns rows
python llm/eval/run_eval.py --dry-run          # cost estimate for a full eval run
python llm/ask.py --dry-run "any question"     # prompt size and per-question cost estimate
```

## UAT plan

Estimated cost about $0.07 per question; the whole plan is about $5–8 with a $10 cap.

| Step | Command | Cost cap | Pass if |
|---|---|---|---|
| 1. Smoke test | `python llm/eval/run_eval.py --ids q01,d01 --max-cost 0.30` | $0.30 | One answer, one decline, both pass |
| 2. Full eval | `python llm/eval/run_eval.py --max-cost 3.00` | $3.00 | Score recorded; every failure reviewed |
| 3. Fix and re-run | Prompt changes go in `ask_v2.md` (keep v1 for comparison), then re-run step 2 | $3.00 | Score up, no new failures |
| 4. Your own questions | `python llm/ask.py "..."` (about 10) | ~$1.00 | Answers make sense; SQL reads correctly |
| 5. Examples page | Pick 10 good runs for `docs/llm_examples.md` (question, SQL, explanation) | free | — |

## Limitations

- Claude can't see values, so it can't sanity-check a number. It checks the shape (row count, columns) and the grader checks correctness on the eval set.
- The policy rules (cross-channel, derived metrics) are enforced by the prompt and measured by the eval, not blocked in code.
- Answers are SQL plus a table, with no written narrative of the numbers. That's a deliberate trade-off for the data policy.
- The grader matches columns by value, not by meaning. A wrong column with coincidentally equal values would pass, which is unlikely on these questions.
