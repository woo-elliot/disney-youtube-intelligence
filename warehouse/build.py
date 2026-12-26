"""Rebuild the DuckDB warehouse from data/raw/, then run the validation checks.

One command rebuilds everything:
    python warehouse/build.py            # rebuild + validate
    python warehouse/build.py --pull     # first download the latest cloud snapshots

Why rebuild from scratch every time instead of updating in place:
  * the warehouse is a pure function of the raw files, so it can never drift
  * it takes a few seconds at this size
  * raw files older than 30 days are purged (YouTube API policy), and a full
    rebuild guarantees the warehouse drops them too

Steps:
  1. delete raw snapshot days that reached the 30-day limit (ingest/retention.py)
  2. delete data/warehouse.duckdb
  3. register the raw Parquet snapshots and config/channels.yaml as tables
  4. run warehouse/sql/*.sql in file-name order (staging -> dims -> facts -> marts)
  5. record build metadata (meta_build), the run logs (meta_runs) and the list of
     stored snapshot days with their delete dates (meta_snapshot_inventory)
  6. run warehouse/validate.py; exit code 1 if any check FAILS
  7. only if validation passed: write the Tableau CSVs to exports/ (warehouse/export.py)
"""

import argparse
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
DB_PATH = ROOT / "data" / "warehouse.duckdb"
SQL_DIR = ROOT / "warehouse" / "sql"
CONFIG_PATH = ROOT / "config" / "channels.yaml"

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "ingest"))
import export  # noqa: E402
import validate  # noqa: E402
from retention import RETENTION_DAYS, purge_expired  # noqa: E402

RUN_LOGS = {"local": RAW_DIR / "run_log.csv", "cloud": RAW_DIR / "ci_run_log.csv"}


def register_inputs(con, last_days=None):
    if not any(RAW_DIR.glob("20*/videos.parquet")):
        sys.exit("No snapshots in data/raw/. Run ingest/snapshot.py or ingest/pull_artifacts.py first.")
    days = sorted(p.parent.name for p in RAW_DIR.glob("20*/videos.parquet"))
    if last_days:  # a published copy with shorter history stays inside the 30-day limit for longer
        first = date.fromisoformat(days[-1]) - timedelta(days=last_days - 1)
        days = [d for d in days if date.fromisoformat(d) >= first]
    videos = [str(RAW_DIR / d / "videos.parquet") for d in days]
    channels_files = [str(RAW_DIR / d / "channels.parquet") for d in days]
    # union_by_name: older snapshots may lack newer columns (e.g. embed_width); those become NULL.
    con.execute(f"""
        CREATE VIEW raw_videos   AS SELECT * FROM read_parquet({videos},   union_by_name = true);
        CREATE VIEW raw_channels AS SELECT * FROM read_parquet({channels_files}, union_by_name = true);
    """)
    channels = [c for c in yaml.safe_load(CONFIG_PATH.read_text())["channels"] if c.get("status") == "ok"]
    con.register("config_df", pd.DataFrame(channels))
    con.execute("CREATE TABLE config_channels AS SELECT * FROM config_df")
    con.unregister("config_df")


def register_meta(con, sql_files, built_at):
    """Pipeline metadata for the Data health page. None of this is YouTube data."""
    snapshot_days = con.execute(
        "SELECT COUNT(DISTINCT snapshot_date), MIN(snapshot_date), MAX(snapshot_date) FROM stg_videos").fetchone()
    # refresh_or_remove_by: the day the OLDEST data in this build reaches the 30-day
    # limit. Any published copy (Tableau Public) must be refreshed or taken down by then.
    con.execute("""CREATE TABLE meta_build AS SELECT ?::TIMESTAMP AS built_at_utc, ? AS snapshot_days,
                   ?::DATE AS first_snapshot, ?::DATE AS last_snapshot,
                   ?::DATE + ? AS refresh_or_remove_by, ? AS sql_files""",
                [built_at, *snapshot_days, snapshot_days[1], RETENTION_DAYS, ", ".join(f.name for f in sql_files)])

    con.execute(f"""
        CREATE TABLE meta_snapshot_inventory AS
        SELECT snapshot_date,
               MIN(snapshot_ts_utc)          AS snapshot_ts_utc,
               COUNT(DISTINCT channel_id)    AS channels,
               COUNT(*)                      AS videos,
               snapshot_date + {RETENTION_DAYS} AS delete_on   -- same rule as ingest/retention.py
        FROM stg_videos GROUP BY snapshot_date ORDER BY snapshot_date""")

    logs = []
    for source, path in RUN_LOGS.items():
        if path.exists():
            df = pd.read_csv(path, dtype={"ci_run_id": "string", "errors": "string"})
            df.insert(0, "source", source)
            logs.append(df)
    runs = pd.concat(logs, ignore_index=True) if logs else pd.DataFrame(columns=["source", "run_ts_utc"])
    runs["run_ts_utc"] = pd.to_datetime(runs["run_ts_utc"], utc=True).dt.tz_localize(None)
    con.register("runs_df", runs)
    con.execute("""CREATE TABLE meta_runs AS
                   SELECT *, 10000 AS daily_quota_limit   -- default YouTube Data API daily quota
                   FROM runs_df ORDER BY run_ts_utc""")
    con.unregister("runs_df")
    return snapshot_days


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pull", action="store_true", help="download cloud snapshots first (needs gh)")
    ap.add_argument("--no-validate", action="store_true")
    ap.add_argument("--no-export", action="store_true", help="skip writing exports/")
    ap.add_argument("--last-days", type=int, metavar="N", help="use only the newest N days (for the published dashboard)")
    args = ap.parse_args()

    if args.pull:
        subprocess.run([sys.executable, str(ROOT / "ingest" / "pull_artifacts.py")], check=True)

    # Downloaded snapshots land in data/raw/ too, so the 30-day rule is applied here as well.
    purged = purge_expired(RAW_DIR, datetime.now(timezone.utc).date())
    if purged:
        print(f"deleted {len(purged)} expired snapshot day(s) (30-day API policy): {', '.join(purged)}")

    DB_PATH.unlink(missing_ok=True)
    con = duckdb.connect(str(DB_PATH))
    con.execute("SET TimeZone = 'UTC'")  # all timestamps are handled as UTC unless converted explicitly
    register_inputs(con, args.last_days)

    sql_files = sorted(SQL_DIR.glob("*.sql"))
    for f in sql_files:
        con.execute(f.read_text())
        print(f"ran {f.name}")

    snapshot_days = register_meta(con, sql_files, datetime.now(timezone.utc).replace(tzinfo=None))

    print(f"\nWarehouse: {DB_PATH.relative_to(ROOT)}  ({snapshot_days[0]} snapshot days, "
          f"{snapshot_days[1]} -> {snapshot_days[2]})")
    tables = con.execute("""SELECT table_name FROM information_schema.tables
                            WHERE table_schema = 'main' AND table_type = 'BASE TABLE' ORDER BY table_name""").fetchall()
    for (t,) in tables:
        print(f"  {t:28} {con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]:>8,} rows")

    ok = True
    if not args.no_validate:
        print()
        ok = validate.run(con)
    if ok and not args.no_export:
        print()
        export.run(con)
    elif not ok:
        print("\nValidation failed, so exports/ was NOT updated.")
    con.close()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
