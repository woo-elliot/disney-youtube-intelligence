"""Ask a question in plain English; Claude writes read-only SQL; the answer table prints here.

    python llm/ask.py "Which Marvel Entertainment trailers had the most views at day 7?"
    python llm/ask.py --dry-run "..."     # free: shows prompt size and the cost estimate, no API call

How it works (docs/llm_agent.md has the full write-up):
  * Claude sees the schema (llm/schema_context.py) and the question. It never sees the data.
  * Two tools: run_sql (test a query; returns only row count + column names, or the error) and
    submit_answer (status answered / refused / cannot_answer, the SQL, a short explanation).
  * At most 3 run_sql calls per question, then it must submit. Errors are fed back so it can fix
    the query (self-correction). Every query passes llm/sql_guard.py: one SELECT, allowlisted
    tables, read-only connection with file access off, 1,000-row cap, 10 s timeout.
  * The final SQL runs locally and the table prints in the terminal. Each run is logged to
    llm/logs/ask_log.jsonl (question, SQL, status, tokens, cost; no result values).

Needs ANTHROPIC_API_KEY in .env (Claude API credits at console.anthropic.com, billed separately
from a Claude subscription).
"""
import argparse
import json
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from llm.schema_context import build_schema_context  # noqa: E402
from llm.sql_guard import ROOT, SqlRejected, connect, describe_result, run_query  # noqa: E402

MODEL = "claude-opus-5-5"
PROMPT_VERSION = "ask_v1"
PROMPT_FILE = ROOT / "llm" / "prompts" / f"{PROMPT_VERSION}.md"
LOG_FILE = ROOT / "llm" / "logs" / "ask_log.jsonl"
DEFAULT_EFFORT = "medium"
MAX_SQL_CALLS = 3      # run_sql calls per question (the brief's "max 3 attempts")
MAX_TURNS = 6          # API calls per question, a hard ceiling on cost
MAX_TOKENS = 16000
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# Claude Opus 5.5 list prices, USD per million tokens (claude-api reference, cached 2026-11-03).
# Cache writes use the 5-minute rate (1.25x input). Used for estimates only.
PRICES = {"input": 4.00, "output": 20.00, "cache_write": 5.00, "cache_read": 0.20}

TOOLS = [
    {
        "name": "run_sql",
        "description": (
            "Run one read-only DuckDB SELECT against the warehouse to test it. Returns the row count and "
            "column names/types, or the error message. Result values are never returned. "
            "At most 3 calls per question."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"sql": {"type": "string", "description": "A single SELECT (or WITH ... SELECT) query."}},
            "required": ["sql"],
            "additionalProperties": False,
        },
    },
    {
        "name": "submit_answer",
        "description": (
            "Finish the question. status 'answered' with the final SQL that ran successfully; 'refused' when a "
            "data rule forbids the question; 'cannot_answer' when the warehouse lacks the data. "
            "Use an empty sql string for refused / cannot_answer."),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["answered", "refused", "cannot_answer"]},
                "sql": {"type": "string"},
                "explanation": {"type": "string", "description": "One or two sentences for the analyst."},
            },
            "required": ["status", "sql", "explanation"],
            "additionalProperties": False,
        },
    },
]


@dataclass
class AgentResult:
    question: str
    status: str = "error"            # answered | refused | cannot_answer | error
    sql: str = ""
    explanation: str = ""
    attempts: list = field(default_factory=list)   # [{sql, ok, message}]
    turns: int = 0
    usage: dict = field(default_factory=lambda: {"input": 0, "output": 0, "cache_write": 0, "cache_read": 0})
    cost_usd: float = 0.0
    stop: str = ""                   # why the loop ended
    model: str = MODEL
    prompt_version: str = PROMPT_VERSION
    effort: str = DEFAULT_EFFORT
    elapsed_sec: float = 0.0
    columns: list = field(default_factory=list)    # local only, never sent to the API
    rows: list = field(default_factory=list)       # local only, never sent to the API

    def log_record(self):
        """What gets logged: everything except result values."""
        d = asdict(self)
        d.pop("rows")
        d["n_rows"] = len(self.rows)
        d["logged_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return d


def system_prompt(con):
    return PROMPT_FILE.read_text(encoding="utf-8").replace("{schema}", build_schema_context(con))


def cost_of(usage):
    return sum(usage[k] * PRICES[k] for k in PRICES) / 1_000_000


def redact_error(message, sql, known=frozenset()):
    """Hide quoted strings in a DuckDB error unless they are the model's own text or schema names.

    Conversion errors can quote a data value (e.g. a title that failed a CAST); that value must
    not reach the model. Kept: text that appears in the model's SQL (its own literals and names)
    and known table/column names (`known`, from schema_identifiers()), so hints like
    'Candidate bindings: "brand"' still help it fix a typo.
    """
    first = str(message).strip().split("\n\nLINE")[0]  # drop DuckDB's caret excerpt beyond the SQL itself

    def repl(m):
        inner = m.group(2)
        parts = inner.lower().split(".")
        if inner in sql or (parts and all(p in known for p in parts)):
            return m.group(0)
        return f"{m.group(1)}<value hidden>{m.group(1)}"

    return re.sub(r"(['\"])(.*?)\1", repl, first)


def schema_identifiers(con):
    """Lower-case names of allowlisted tables and their columns (safe to show the model)."""
    from llm.sql_guard import ALLOWED_TABLES

    rows = con.execute(
        "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'main'").fetchall()
    names = {t.lower() for t in ALLOWED_TABLES}
    names |= {c.lower() for t, c in rows if t in ALLOWED_TABLES}
    return frozenset(names)


def _add_usage(result, usage):
    result.usage["input"] += usage.input_tokens or 0
    result.usage["output"] += usage.output_tokens or 0
    result.usage["cache_write"] += getattr(usage, "cache_creation_input_tokens", 0) or 0
    result.usage["cache_read"] += getattr(usage, "cache_read_input_tokens", 0) or 0


def _valid_submission(inp):
    return (isinstance(inp, dict) and inp.get("status") in ("answered", "refused", "cannot_answer")
            and isinstance(inp.get("sql"), str) and isinstance(inp.get("explanation"), str))


def ask(question, client=None, con=None, effort=DEFAULT_EFFORT, log=True):
    """Run the agent on one question. client/con can be injected (tests use fakes)."""
    own_con = con is None
    con = con or connect()
    if client is None:
        import anthropic
        client = anthropic.Anthropic()
    result = AgentResult(question=question, effort=effort)
    start = time.monotonic()
    try:
        system = [{"type": "text", "text": system_prompt(con), "cache_control": {"type": "ephemeral"}}]
        messages = [{"role": "user", "content": question}]
        known = schema_identifiers(con)
        sql_calls = 0
        nudged = False
        submission = None

        while result.turns < MAX_TURNS:
            result.turns += 1
            resp = client.beta.messages.create(
                model=MODEL,
                max_tokens=MAX_TOKENS,
                system=system,
                tools=TOOLS,
                messages=messages,
                output_config={"effort": effort},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
            _add_usage(result, resp.usage)

            if resp.stop_reason == "refusal":
                result.stop = "model_refusal"
                break
            if resp.stop_reason == "max_tokens":
                result.stop = "max_tokens"
                break

            messages.append({"role": "assistant", "content": resp.content})
            tool_uses = [b for b in resp.content if b.type == "tool_use"]

            if not tool_uses:
                text = " ".join(b.text for b in resp.content if b.type == "text").strip()
                if nudged:
                    result.status, result.explanation, result.stop = "cannot_answer", text, "no_submit"
                    break
                nudged = True
                messages.append({"role": "user", "content": "Please finish by calling submit_answer."})
                continue

            tool_results = []
            for tu in tool_uses:
                if tu.name == "run_sql":
                    sql = tu.input.get("sql", "") if isinstance(tu.input, dict) else ""
                    if sql_calls >= MAX_SQL_CALLS:
                        content, is_error = "Limit of 3 run_sql calls reached. Call submit_answer now.", True
                    else:
                        sql_calls += 1
                        try:
                            content, is_error = describe_result(run_query(con, sql)), False
                        except (SqlRejected, duckdb.Error) as e:
                            content, is_error = f"Error: {redact_error(e, sql, known)}", True
                        result.attempts.append({"sql": sql, "ok": not is_error, "message": content})
                elif tu.name == "submit_answer" and _valid_submission(tu.input):
                    submission = tu.input
                    content, is_error = "Received.", False
                else:
                    content, is_error = f"Unknown tool or invalid input for {tu.name}.", True
                tool_results.append({"type": "tool_result", "tool_use_id": tu.id,
                                     "content": content, "is_error": is_error})
            if submission:
                result.stop = "submitted"
                break
            messages.append({"role": "user", "content": tool_results})
        else:
            result.stop = "max_turns"

        if submission:
            result.status = submission["status"]
            result.sql = submission["sql"].strip()
            result.explanation = submission["explanation"].strip()
            if result.status == "answered":
                try:  # the submitted SQL goes through the same guard again before it runs locally
                    q = run_query(con, result.sql)
                    result.columns, result.rows = q.columns, q.rows
                except (SqlRejected, duckdb.Error) as e:
                    result.status, result.stop = "error", f"final_sql_failed: {redact_error(e, result.sql, known)}"
    finally:
        result.cost_usd = round(cost_of(result.usage), 5)
        result.elapsed_sec = round(time.monotonic() - start, 2)
        if own_con:
            con.close()
        if log:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with LOG_FILE.open("a", encoding="utf-8") as f:
                f.write(json.dumps(result.log_record(), default=str) + "\n")
    return result


def estimate_question_cost(prompt_tokens, turns=3, output_per_turn=900, warm=True):
    """Rough per-question cost estimate (no API call).

    The system prompt (tools + schema) is cached: written once (cold), then read on every API
    call. Each turn re-sends the conversation so far, so uncached input grows with the turns.
    output_per_turn includes thinking tokens. warm=True means an earlier question in the last
    5 minutes already wrote the cache (true for every eval question after the first).
    """
    history = sum(output_per_turn * t + 150 * t for t in range(turns))  # earlier turns re-sent as input
    usage = {"input": 100 * turns + history,
             "output": output_per_turn * turns,
             "cache_write": 0 if warm else prompt_tokens,
             "cache_read": prompt_tokens * (turns if warm else turns - 1)}
    return cost_of(usage), usage


def print_result(r, max_rows=50):
    import pandas as pd

    print(f"\nStatus: {r.status}   ({r.turns} API call(s), {len(r.attempts)} SQL attempt(s), "
          f"~${r.cost_usd:.3f}, {r.elapsed_sec:.1f}s)")
    if r.explanation:
        print(f"\n{r.explanation}")
    if r.sql:
        print(f"\nSQL:\n{r.sql}")
    if r.status == "answered":
        df = pd.DataFrame(r.rows, columns=r.columns)
        print(f"\nResult ({len(df)} row(s){', first ' + str(max_rows) if len(df) > max_rows else ''}):")
        with pd.option_context("display.max_columns", 20, "display.width", 160, "display.max_colwidth", 60):
            print(df.head(max_rows).to_string(index=False) if len(df) else "(no rows)")
    elif r.status == "error":
        print(f"\nStopped: {r.stop}")
    print("\nSource: YouTube Data API (public statistics, at most 30 days old).")


def main():
    parser = argparse.ArgumentParser(description="Ask the warehouse a question in plain English.")
    parser.add_argument("question")
    parser.add_argument("--effort", default=DEFAULT_EFFORT, choices=["low", "medium", "high", "xhigh", "max"])
    parser.add_argument("--dry-run", action="store_true", help="No API call: print prompt size and cost estimate.")
    parser.add_argument("--show-prompt", action="store_true", help="With --dry-run, print the full system prompt.")
    args = parser.parse_args()

    if args.dry_run:
        con = connect()
        prompt = system_prompt(con)
        con.close()
        tokens = len(prompt) // 4
        cost, _ = estimate_question_cost(tokens)
        cold, _ = estimate_question_cost(tokens, warm=False)
        if args.show_prompt:
            print(prompt)
        print(f"Model {MODEL}, prompt {PROMPT_VERSION}, effort {args.effort}")
        print(f"System prompt: {len(prompt):,} characters (~{tokens:,} tokens). Nothing was sent.")
        print(f"Estimated cost per question: ~${cost:.3f} with a warm cache, ~${cold:.3f} for the first one.")
        return

    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY is empty. Add your Claude API key to .env (see docs/llm_agent.md, Setup).")
    print_result(ask(args.question, effort=args.effort))


if __name__ == "__main__":
    main()
