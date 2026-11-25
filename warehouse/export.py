"""Write the dashboard tables from the warehouse to exports/ as CSV for Tableau.

Normally run by `python warehouse/build.py` (only after validation passes).
Run on its own against an existing warehouse:
    python warehouse/export.py

What is exported, and why only this:
  * the marts (each one powers one dashboard page) plus dim_channel and dim_date
  * the meta_* tables, which power the Data health page (pipeline data, not YouTube data)
  * NOT the fact tables or dim_video. The marts already carry every field the
    dashboard uses, and keeping the export small means less YouTube data leaves the
    warehouse and gets uploaded to Tableau Public (data minimization).

exports/ is git-ignored: it holds YouTube API data, which may be stored for at
most 30 days (API policy III.E.4). Every export first deletes the old CSVs, so the
folder never keeps data the warehouse has already dropped.

_manifest.csv lists every file with its row count, the build time, the snapshot
range and refresh_or_remove_by: the day the oldest data reaches 30 days. The
published Tableau workbook must be refreshed or taken down by that date.
"""

import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "warehouse.duckdb"
EXPORT_DIR = ROOT / "exports"

TABLES = [
    # Page 1: Portfolio overview
    "mart_brand_daily",
    # Page 2: Release performance
    "mart_video_first_n_days",
    # Page 3: Format & timing
    "mart_format_performance",
    "mart_title_features",
    "mart_publish_timing",
    # Page 4: What's moving now
    "mart_video_movers",
    "mart_channel_views_split",
    # Page 5: Data health (pipeline metadata, not YouTube data)
    "meta_build",
    "meta_validation",
    "meta_snapshot_inventory",
    "meta_runs",
    # Shared lookups
    "dim_channel",
    "dim_date",
]


def run(con):
    EXPORT_DIR.mkdir(exist_ok=True)
    for old in EXPORT_DIR.glob("*.csv"):
        old.unlink()

    rows = []
    for t in TABLES:
        path = EXPORT_DIR / f"{t}.csv"
        # Timestamps are written as ISO 8601 without a time zone; every one is UTC
        # unless the column name ends in _pt.
        con.execute(f"COPY (SELECT * FROM {t}) TO '{path}' (HEADER, DELIMITER ',', TIMESTAMPFORMAT '%Y-%m-%d %H:%M:%S')")
        n = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        cols = len(con.execute(f"DESCRIBE {t}").fetchall())
        rows.append((t, n, cols))

    built_at, first, last, remove_by = con.execute(
        "SELECT built_at_utc, first_snapshot, last_snapshot, refresh_or_remove_by FROM meta_build").fetchone()
    with (EXPORT_DIR / "_manifest.csv").open("w") as f:
        f.write("file,rows,columns,built_at_utc,first_snapshot,last_snapshot,refresh_or_remove_by\n")
        for t, n, cols in rows:
            f.write(f"{t}.csv,{n},{cols},{built_at:%Y-%m-%d %H:%M:%S},{first},{last},{remove_by}\n")

    print(f"Exported {len(rows)} tables to {EXPORT_DIR.relative_to(ROOT)}/")
    for t, n, cols in rows:
        print(f"  {t + '.csv':32} {n:>7,} rows  {cols:>3} cols")
    print(f"Published dashboard must be refreshed or taken down by {remove_by} (30-day API policy).")


if __name__ == "__main__":
    if not DB_PATH.exists():
        sys.exit("No warehouse yet. Run: python warehouse/build.py")
    run(duckdb.connect(str(DB_PATH), read_only=True))
