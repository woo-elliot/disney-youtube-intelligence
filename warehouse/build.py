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
  1. delete data/warehouse.duckdb
  2. register the raw Parquet snapshots and config/channels.yaml as tables
  3. run warehouse/sql/*.sql in file-name order (staging -> dims -> facts -> marts)
  4. record build metadata in meta_build
  5. run warehouse/validate.py; exit code 1 if any check FAILS
"""

import argparse
import subprocess
import sys
from datetime import datetime, timezone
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
import validate  # noqa: E402


def register_inputs(con):
    if not any(RAW_DIR.glob("20*/videos.parquet")):
        sys.exit("No snapshots in data/raw/. Run ingest/snapshot.py or ingest/pull_artifacts.py first.")
    # union_by_name: older snapshots may lack newer columns (e.g. embed_width); those become NULL.
    con.execute(f"""
        CREATE VIEW raw_videos   AS SELECT * FROM read_parquet('{RAW_DIR}/20*/videos.parquet',   union_by_name = true);
        CREATE VIEW raw_channels AS SELECT * FROM read_parquet('{RAW_DIR}/20*/channels.parquet', union_by_name = true);
    """)
    channels = [c for c in yaml.safe_load(CONFIG_PATH.read_text())["channels"] if c.get("status") == "ok"]
    con.register("config_df", pd.DataFrame(channels))
    con.execute("CREATE TABLE config_channels AS SELECT * FROM config_df")
    con.unregister("config_df")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pull", action="store_true", help="download cloud snapshots first (needs gh)")
    ap.add_argument("--no-validate", action="store_true")
    args = ap.parse_args()

    if args.pull:
        subprocess.run([sys.executable, str(ROOT / "ingest" / "pull_artifacts.py")], check=True)

    DB_PATH.unlink(missing_ok=True)
    con = duckdb.connect(str(DB_PATH))
    con.execute("SET TimeZone = 'UTC'")  # all timestamps are handled as UTC unless converted explicitly
    register_inputs(con)

    sql_files = sorted(SQL_DIR.glob("*.sql"))
    for f in sql_files:
        con.execute(f.read_text())
        print(f"ran {f.name}")

    snapshot_days = con.execute("SELECT COUNT(DISTINCT snapshot_date), MIN(snapshot_date), MAX(snapshot_date) FROM stg_videos").fetchone()
    con.execute("""CREATE TABLE meta_build AS SELECT ? AS built_at_utc, ? AS snapshot_days,
                   ? AS first_snapshot, ? AS last_snapshot, ? AS sql_files""",
                [datetime.now(timezone.utc).replace(tzinfo=None), *snapshot_days, ", ".join(f.name for f in sql_files)])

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
    con.close()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
