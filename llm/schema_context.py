"""Build the schema description the NL-to-SQL agent sees. Schema only, never data.

The context has three parts:
  1. tables and columns (names and types from the warehouse's information_schema),
  2. the matching sections of docs/data_dictionary.md (definitions, grain, caveats),
  3. the allowed values of a few label columns (channel names from config/channels.yaml and
     category labels this project defines, e.g. format = 'Short' / 'Long-form'), so filters
     are spelled right.

No row values from YouTube (titles, counts, dates) are included. tests/test_llm.py checks this.

Run directly to print the context and a rough token estimate (free, no API call):
    python llm/schema_context.py
"""
import re
from pathlib import Path

try:
    from llm.sql_guard import ALLOWED_TABLES, ROOT, connect
except ImportError:  # run as a script: python llm/schema_context.py
    from sql_guard import ALLOWED_TABLES, ROOT, connect

DICTIONARY = ROOT / "docs" / "data_dictionary.md"

# Label columns whose distinct values are project-defined categories or configured channel
# names (not YouTube row data). Their values go into the prompt so filters match exactly.
LABEL_COLUMNS = [
    ("dim_channel", "brand"),
    ("dim_video", "format"),
    ("dim_video", "content_type"),
    ("dim_video", "title_length_bucket"),
    ("dim_video", "publish_day_of_week_pt"),
    ("mart_video_movers", "segment"),
    ("mart_channel_views_split", "segment"),
    ("mart_title_features", "feature"),
    ("mart_title_features", "feature_value"),
    ("meta_validation", "status"),
]
# Labels that are valid even when today's data has none of them.
EXTRA_LABELS = {("meta_validation", "status"): ["FAIL", "PASS", "WARN"]}


def table_columns(con):
    out = {}
    for table in ALLOWED_TABLES:
        rows = con.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'main' AND table_name = ? ORDER BY ordinal_position", [table]).fetchall()
        out[table] = rows
    return out


def label_values(con):
    out = {}
    for table, col in LABEL_COLUMNS:
        vals = con.execute(f'SELECT DISTINCT "{col}" FROM {table} WHERE "{col}" IS NOT NULL ORDER BY 1').fetchall()
        out[(table, col)] = sorted({v for (v,) in vals} | set(EXTRA_LABELS.get((table, col), [])))
    return out


def dictionary_sections(text):
    """Map table name -> its section of the data dictionary (heading through the next heading)."""
    sections = {}
    parts = re.split(r"(?m)^(?=#{2,3} )", text)
    for part in parts:
        m = re.match(r"### `([a-z_]+)`", part)
        if m:
            sections[m.group(1)] = part.strip()
        elif part.startswith("## Meta"):
            sections["_meta"] = part.strip()
    conv = re.search(r"\*\*Conventions\*\*(.*?)\*\*Tables at a glance\*\*", text, re.S)
    sections["_conventions"] = conv.group(1).strip() if conv else ""
    return sections


def build_schema_context(con=None):
    own = con is None
    con = con or connect()
    try:
        cols = table_columns(con)
        labels = label_values(con)
    finally:
        if own:
            con.close()
    sections = dictionary_sections(DICTIONARY.read_text(encoding="utf-8"))

    out = ["## Tables you can query (DuckDB SQL)", ""]
    for table, columns in cols.items():
        out.append(f"- `{table}`: " + ", ".join(f"{c} {t}" for c, t in columns))
    out += ["", "## Allowed values for label columns", ""]
    for (table, col), vals in labels.items():
        out.append(f"- `{table}.{col}`: " + ", ".join(f"'{v}'" for v in vals))
    out += ["", "## Conventions (from the data dictionary)", "", sections["_conventions"], "",
            "## Table definitions (from the data dictionary)", ""]
    for table in ALLOWED_TABLES:
        if table in sections:
            out += [sections[table], ""]
    if "_meta" in sections:
        out += [sections["_meta"], ""]
    return "\n".join(out).strip() + "\n"


if __name__ == "__main__":
    ctx = build_schema_context()
    print(ctx)
    print(f"--- {len(ctx):,} characters, roughly {len(ctx) // 4:,} tokens")
