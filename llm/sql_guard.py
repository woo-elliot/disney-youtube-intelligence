"""Guardrails for agent-written SQL: read-only, allowlisted tables, row limit, timeout.

These rules are enforced in code, not only asked for in the prompt:

1. The warehouse is opened read-only with external access disabled, so SQL cannot write,
   read local files (read_csv, 'file.csv', glob), install extensions or change settings.
2. Exactly one statement, and it must be a SELECT (WITH ... SELECT counts).
3. Only tables in ALLOWED_TABLES may be referenced (the documented dims, facts, marts and
   meta tables; raw/staging layers are out of scope).
4. Results are capped at MAX_ROWS rows and queries are cancelled after TIMEOUT_SEC seconds.

describe_result() is what the model is shown after a query runs: row count and column
names/types only, never the values. YouTube API data stays on this machine (README
"Data policy"; docs/llm_agent.md).
"""
import threading
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
WAREHOUSE = ROOT / "data" / "warehouse.duckdb"

MAX_ROWS = 1000
TIMEOUT_SEC = 10.0

ALLOWED_TABLES = (
    "dim_channel", "dim_video", "dim_date",
    "fact_video_daily", "fact_channel_daily",
    "mart_brand_daily", "mart_video_first_n_days", "mart_format_performance",
    "mart_title_features", "mart_publish_timing", "mart_video_movers", "mart_channel_views_split",
    "meta_build", "meta_snapshot_inventory", "meta_validation", "meta_runs",
)


class SqlRejected(ValueError):
    """The SQL broke a guardrail before it ran."""


@dataclass
class QueryResult:
    columns: list
    types: list
    rows: list
    truncated: bool = False
    elapsed_sec: float = 0.0
    extra: dict = field(default_factory=dict)


def connect(path=WAREHOUSE):
    if not Path(path).exists():
        raise FileNotFoundError(f"{path} not found. Run: python warehouse/build.py --pull")
    return duckdb.connect(str(path), read_only=True,
                          config={"enable_external_access": False, "lock_configuration": True})


def _strip(sql):
    sql = sql.strip()
    while sql.endswith(";"):
        sql = sql[:-1].rstrip()
    return sql


def check_sql(con, sql):
    """Raise SqlRejected unless sql is a single SELECT over allowlisted tables. Returns cleaned SQL."""
    sql = _strip(sql or "")
    if not sql:
        raise SqlRejected("Empty query.")
    try:
        statements = con.extract_statements(sql)
    except duckdb.Error as e:
        raise SqlRejected(f"SQL does not parse: {e}") from None
    if len(statements) != 1:
        raise SqlRejected(f"Send exactly one statement (got {len(statements)}).")
    if statements[0].type != duckdb.StatementType.SELECT:
        raise SqlRejected(f"Only SELECT queries are allowed (got {statements[0].type.name}).")
    tables, functions, ctes = referenced_objects(con, sql)
    blocked = sorted({t for t in tables if t.lower() not in ALLOWED_TABLES and t.lower() not in ctes})
    if blocked:
        raise SqlRejected(f"Table(s) not available to the agent: {', '.join(blocked)}. "
                          f"Use only: {', '.join(ALLOWED_TABLES)}.")
    bad_funcs = sorted({f for f in functions if f.lower() not in ALLOWED_TABLE_FUNCTIONS})
    if bad_funcs:
        raise SqlRejected(f"Table function(s) not allowed: {', '.join(bad_funcs)}.")
    return sql


# Table functions that only generate values (date spines etc.); everything else is blocked.
ALLOWED_TABLE_FUNCTIONS = {"range", "generate_series", "unnest"}


def referenced_objects(con, sql):
    """Tables, table functions and CTE names in the parsed query tree (json_serialize_sql).

    Used instead of DuckDB's get_table_names(), which fails on JOIN ... USING in DuckDB 2.0.
    Tables qualified with another catalog or schema than this warehouse's are reported in full
    so they fail the allowlist.
    """
    import json

    tree = json.loads(con.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
    if tree.get("error"):
        raise SqlRejected(f"SQL does not parse: {tree.get('error_message', '')}")
    tables, functions, ctes = [], [], set()

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "BASE_TABLE":
                name = node.get("table_name", "")
                catalog, schema = node.get("catalog_name", ""), node.get("schema_name", "")
                ok_prefix = catalog in ("", "warehouse") and schema in ("", "main")
                tables.append(name if ok_prefix else ".".join(p for p in (catalog, schema, name) if p))
            elif node.get("type") == "TABLE_FUNCTION":
                functions.append((node.get("function") or {}).get("function_name", "?"))
            for entry in (node.get("cte_map") or {}).get("map", []):
                ctes.add(str(entry.get("key", "")).lower())
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(tree)
    return tables, functions, ctes


def run_query(con, sql, max_rows=MAX_ROWS, timeout_sec=TIMEOUT_SEC):
    """Check, then run with a row cap and a timeout. Raises SqlRejected or duckdb.Error."""
    import time

    sql = check_sql(con, sql)
    timer = threading.Timer(timeout_sec, con.interrupt)
    start = time.monotonic()
    timer.start()
    try:
        cur = con.execute(f"SELECT * FROM ({sql}) AS agent_query LIMIT {max_rows + 1}")
        rows = cur.fetchall()
        columns = [d[0] for d in cur.description]
        types = [str(d[1]) for d in cur.description]
    except duckdb.InterruptException:
        raise SqlRejected(f"Query took longer than {timeout_sec:g} s and was cancelled. "
                          "Filter earlier or use a pre-aggregated mart.") from None
    finally:
        timer.cancel()
    truncated = len(rows) > max_rows
    return QueryResult(columns, types, rows[:max_rows], truncated, time.monotonic() - start)


def describe_result(result):
    """What the model sees after a successful query: shape only, no values."""
    cols = ", ".join(f"{c} ({t})" for c, t in zip(result.columns, result.types))
    n = len(result.rows)
    lines = [f"Query ran. {n}{'+' if result.truncated else ''} row(s). Columns: {cols}."]
    if n == 0:
        lines.append("Zero rows: check filters (exact brand / label spelling, date range, NULL day-N values).")
    if result.truncated:
        lines.append(f"Result was capped at {MAX_ROWS} rows; aggregate or add a LIMIT if the question wants fewer.")
    lines.append("Values are not shown to you (data policy). If the shape fits the question, submit the answer.")
    return " ".join(lines)
