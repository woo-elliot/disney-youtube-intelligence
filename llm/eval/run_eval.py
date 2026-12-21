"""Run the graded eval for llm/ask.py.

Free checks (no API calls):
    python llm/eval/run_eval.py --gold-only     # every gold query runs and returns rows
    python llm/eval/run_eval.py --dry-run       # cost estimate for a full run

Paid run (Claude API credits; stops early once --max-cost is reached):
    python llm/eval/run_eval.py --max-cost 3.00
    python llm/eval/run_eval.py --ids q01,d01 --max-cost 0.50

Writes llm/eval/results/<UTC timestamp>_<prompt version>.json: per case the status, pass/fail,
reason, SQL, attempts, tokens and cost. Result values are never written (data policy).
"""
import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from llm import ask as agent  # noqa: E402
from llm.eval.grade import grade_case  # noqa: E402
from llm.sql_guard import ROOT, connect, run_query  # noqa: E402

QUESTIONS = ROOT / "llm" / "eval" / "questions.yaml"
RESULTS_DIR = ROOT / "llm" / "eval" / "results"


def load_cases(ids=None):
    cases = yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))
    if ids:
        wanted = set(ids)
        cases = [c for c in cases if c["id"] in wanted]
        missing = wanted - {c["id"] for c in cases}
        if missing:
            sys.exit(f"Unknown case id(s): {', '.join(sorted(missing))}")
    return cases


def check_gold(cases, con):
    """Free sanity check: every gold query passes the guard, runs, and returns at least one row."""
    problems = 0
    for c in cases:
        if c["expect"] != "answered":
            continue
        try:
            r = run_query(con, c["gold_sql"])
            flag = "" if r.rows and not r.truncated else "  <-- check: " + ("no rows" if not r.rows else "row cap hit")
            problems += bool(flag)
            print(f"  {c['id']:4} {len(r.rows):>4} row(s) x {len(r.columns)} col(s){flag}")
        except Exception as e:  # noqa: BLE001 - report every failure, keep going
            problems += 1
            print(f"  {c['id']:4} FAILED: {e}")
    return problems


def summarize(records):
    by_cat = defaultdict(lambda: [0, 0])
    for r in records:
        by_cat[r["category"]][0] += r["passed"]
        by_cat[r["category"]][1] += 1
    passed = sum(r["passed"] for r in records)
    lines = [f"Passed {passed}/{len(records)}", "", "| Category | Passed |", "|---|---|"]
    lines += [f"| {cat} | {p}/{n} |" for cat, (p, n) in sorted(by_cat.items())]
    return "\n".join(lines)


def run(cases, client, con, effort, max_cost, log=True):
    records, spent = [], 0.0
    for i, case in enumerate(cases, 1):
        if spent >= max_cost:
            print(f"Stopping: spend ${spent:.2f} reached --max-cost ${max_cost:.2f} ({len(cases) - i + 1} case(s) not run).")
            break
        result = agent.ask(case["question"], client=client, con=con, effort=effort, log=log)
        try:
            passed, reason = grade_case(case, result, con, run_query)
        except Exception as e:  # noqa: BLE001 - a broken gold query must not stop the run
            passed, reason = False, f"grading error: {e}"
        spent += result.cost_usd
        records.append({
            "id": case["id"], "category": case["category"], "expect": case["expect"],
            "question": case["question"], "status": result.status, "passed": passed, "reason": reason,
            "sql": result.sql, "explanation": result.explanation,
            "sql_attempts": len(result.attempts), "failed_attempts": sum(not a["ok"] for a in result.attempts),
            "turns": result.turns, "stop": result.stop, "usage": result.usage, "cost_usd": result.cost_usd,
        })
        print(f"[{i:>2}/{len(cases)}] {case['id']:4} {'PASS' if passed else 'FAIL'}  {reason:40.40}  "
              f"${result.cost_usd:.3f}  (total ${spent:.2f})")
    return records, spent


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--gold-only", action="store_true", help="Free: check the gold queries, no API calls.")
    p.add_argument("--dry-run", action="store_true", help="Free: estimate the cost of a full run.")
    p.add_argument("--ids", help="Comma-separated case ids to run (default: all).")
    p.add_argument("--effort", default=agent.DEFAULT_EFFORT, choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument("--max-cost", type=float, default=3.00, help="Stop starting new cases once spend reaches this (USD).")
    args = p.parse_args()

    cases = load_cases(args.ids.split(",") if args.ids else None)
    con = connect()

    if args.gold_only:
        print(f"Checking {sum(c['expect'] == 'answered' for c in cases)} gold queries (free, local):")
        problems = check_gold(cases, con)
        print("All gold queries OK." if not problems else f"{problems} gold query problem(s).")
        sys.exit(1 if problems else 0)

    if args.dry_run:
        tokens = len(agent.system_prompt(con)) // 4
        per_answer, _ = agent.estimate_question_cost(tokens, turns=3)
        per_decline, _ = agent.estimate_question_cost(tokens, turns=1)
        n_ans = sum(c["expect"] == "answered" for c in cases)
        n_dec = len(cases) - n_ans
        total = per_answer * n_ans + per_decline * n_dec
        print(f"{len(cases)} cases ({n_ans} answerable, {n_dec} should be declined), model {agent.MODEL}, "
              f"effort {args.effort}. Estimated cost: ~${total:.2f} (budget guard --max-cost {args.max_cost:.2f}). "
              "Nothing was sent.")
        return

    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY is empty. Add your Claude API key to .env (see docs/llm_agent.md, Setup).")
    import anthropic

    print(f"Running {len(cases)} case(s) on {agent.MODEL} (prompt {agent.PROMPT_VERSION}, effort {args.effort}), "
          f"budget ${args.max_cost:.2f}")
    records, spent = run(cases, anthropic.Anthropic(), con, args.effort, args.max_cost)
    summary = summarize(records)
    print("\n" + summary + f"\n\nTotal cost: ${spent:.2f}")

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = RESULTS_DIR / f"{stamp}_{agent.PROMPT_VERSION}_{args.effort}.json"
    out.write_text(json.dumps({"model": agent.MODEL, "prompt_version": agent.PROMPT_VERSION, "effort": args.effort,
                               "run_at_utc": stamp, "total_cost_usd": round(spent, 4), "summary": summary,
                               "cases": records}, indent=2, default=str), encoding="utf-8")
    print(f"Saved {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
