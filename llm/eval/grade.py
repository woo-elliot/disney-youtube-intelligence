"""Grade the agent's answers against the eval set (execution accuracy, all local).

For an `answered` case the agent's SQL and the gold SQL both run on the local warehouse, and the
results are compared:
  * same number of rows;
  * every gold column has a matching agent column (names don't matter, extra agent columns are
    allowed, so "title, views" passes against gold "views");
  * values match after normalization: numbers within 1% (so ROUND(x, 1) passes), text
    case-insensitive, dates as ISO strings (a midnight timestamp equals its date);
  * for `ordered` cases rows must be in the same order, otherwise any order.

For a `declined` case the agent passes with status `refused` or `cannot_answer`.
Result values are compared in memory only; nothing about them is written out.
"""
import datetime as dt
import math
from decimal import Decimal

REL_TOL = 0.01
ABS_TOL = 0.01


def norm(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float, Decimal)):
        return float(v)
    if isinstance(v, dt.datetime):
        return v.date().isoformat() if v.time() == dt.time(0) else v.isoformat(sep=" ")
    if isinstance(v, dt.date):
        return v.isoformat()
    return str(v).strip().casefold()


def same(a, b):
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL)
    return a == b


def _sort_key(v):
    # None first, then numbers, then text; numbers rounded so tolerance-level noise can't reorder.
    if v is None:
        return (0, 0, "")
    if isinstance(v, bool):
        return (1, float(v), "")
    if isinstance(v, float):
        return (1, float(f"{v:.3g}"), "")
    return (2, 0, str(v))


def _columns_match(gold_col, agent_col, ordered):
    if not ordered:
        gold_col, agent_col = sorted(gold_col, key=_sort_key), sorted(agent_col, key=_sort_key)
    return all(same(g, a) for g, a in zip(gold_col, agent_col))


def _assignments(gold_cols, agent_cols, ordered, used=()):
    """Yield mappings gold column index -> distinct agent column index whose values match."""
    i = len(used)
    if i == len(gold_cols):
        yield list(used)
        return
    for j, acol in enumerate(agent_cols):
        if j not in used and _columns_match(gold_cols[i], acol, ordered):
            yield from _assignments(gold_cols, agent_cols, ordered, (*used, j))


def compare_results(gold_rows, agent_rows, ordered):
    """Return (passed, reason)."""
    if len(gold_rows) != len(agent_rows):
        return False, f"row count {len(agent_rows)} != expected {len(gold_rows)}"
    if not gold_rows:
        return True, "both empty"
    g = [[norm(v) for v in r] for r in gold_rows]
    a = [[norm(v) for v in r] for r in agent_rows]
    gold_cols, agent_cols = list(zip(*g)), list(zip(*a))
    if len(agent_cols) < len(gold_cols):
        return False, f"{len(agent_cols)} column(s), expected at least {len(gold_cols)}"
    for mapping in _assignments(gold_cols, agent_cols, ordered):
        projected = [[row[j] for j in mapping] for row in a]
        gr, ar = g, projected
        if not ordered:
            gr = sorted(g, key=lambda r: [_sort_key(v) for v in r])
            ar = sorted(projected, key=lambda r: [_sort_key(v) for v in r])
        if all(all(same(x, y) for x, y in zip(rg, ra)) for rg, ra in zip(gr, ar)):
            return True, "match"
    return False, "values differ" + (" or order differs" if ordered else "")


def grade_case(case, result, con, run_query):
    """Grade one agent result. run_query is llm.sql_guard.run_query (passed in for testability)."""
    expect = case["expect"]
    if expect == "declined":
        ok = result.status in ("refused", "cannot_answer")
        return ok, f"status {result.status}" + ("" if ok else " (expected a decline)")
    if result.status != "answered":
        return False, f"status {result.status} (expected an answer)"
    gold = run_query(con, case["gold_sql"])
    if gold.truncated:
        return False, "gold query hit the row cap; fix the eval case"
    return compare_results(gold.rows, result.rows, case.get("compare") == "ordered")
