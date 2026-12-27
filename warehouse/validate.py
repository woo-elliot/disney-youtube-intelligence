"""Data quality checks, run after every warehouse build.

Each check returns PASS, WARN or FAIL plus a short detail:
  FAIL = the data is wrong or breaks a rule; the build exits with code 1
  WARN = worth a look, but expected sometimes (e.g. YouTube correcting counts down)

The results are printed, stored in the warehouse table meta_validation, and written
to data/validation_report.md (git-ignored; it is regenerated on every build).

Run on its own against an existing warehouse:
    python warehouse/validate.py
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ingest"))
from retention import RETENTION_DAYS  # noqa: E402  (one definition of the 30-day rule)

DB_PATH = ROOT / "data" / "warehouse.duckdb"
REPORT_PATH = ROOT / "data" / "validation_report.md"

MAX_ROWCOUNT_CHANGE = 0.20 # warn if tracked videos change by more than 20% day over day


def one(con, sql):
    return con.execute(sql).fetchone()[0]


def checks(con, today):
    """Yield (check name, status, detail). Each check is small and explains its why."""

    # 1. Grain: one row per video per day. Duplicates would double-count views.
    n = one(con, "SELECT COUNT(*) FROM (SELECT video_id, snapshot_date FROM stg_videos GROUP BY ALL HAVING COUNT(*) > 1)")
    yield "No duplicate (video_id, snapshot_date)", "PASS" if n == 0 else "FAIL", f"{n} duplicate keys"

    n = one(con, "SELECT COUNT(*) FROM (SELECT channel_id, snapshot_date FROM stg_channels GROUP BY ALL HAVING COUNT(*) > 1)")
    yield "No duplicate (channel_id, snapshot_date)", "PASS" if n == 0 else "FAIL", f"{n} duplicate keys"

    # 2. Required keys present.
    n = one(con, "SELECT COUNT(*) FROM stg_videos WHERE video_id IS NULL OR channel_id IS NULL OR snapshot_date IS NULL OR published_at_utc IS NULL")
    yield "No NULL keys in videos", "PASS" if n == 0 else "FAIL", f"{n} rows with a NULL key"

    # 3. Referential integrity: every video belongs to a configured channel.
    n = one(con, "SELECT COUNT(DISTINCT video_id) FROM stg_videos WHERE channel_id NOT IN (SELECT channel_id FROM dim_channel)")
    yield "Every video maps to a known channel", "PASS" if n == 0 else "FAIL", f"{n} orphan videos"

    # 4. Completeness: every configured channel appears in every snapshot day.
    missing = con.execute("""
        SELECT d.snapshot_date, c.brand
        FROM (SELECT DISTINCT snapshot_date FROM stg_channels) d
        CROSS JOIN dim_channel c
        LEFT JOIN stg_channels s ON s.snapshot_date = d.snapshot_date AND s.channel_id = c.channel_id
        WHERE s.channel_id IS NULL ORDER BY 1""").fetchall()
    yield ("Every channel present in every snapshot", "PASS" if not missing else "FAIL",
           "all present" if not missing else "; ".join(f"{d} {b}" for d, b in missing[:5]))

    # 5. Negative daily deltas. YouTube occasionally removes spam views/likes, so
    #    this is a WARN with examples rather than a FAIL.
    neg = con.execute("""
        SELECT SUM((views_gained < 0)::INT), SUM((likes_gained < 0)::INT), SUM((comments_gained < 0)::INT)
        FROM fact_video_daily""").fetchone()
    neg = [x or 0 for x in neg]
    yield ("No negative daily deltas", "PASS" if sum(neg) == 0 else "WARN",
           f"views {neg[0]}, likes {neg[1]}, comments {neg[2]} negative rows (YouTube count corrections)")

    # 6. Freshness: the daily job should have produced yesterday's or today's snapshot.
    latest = one(con, "SELECT MAX(snapshot_date) FROM stg_videos")
    age = (today - latest).days
    yield "Latest snapshot <= 1 day old", "PASS" if age <= 1 else "FAIL", f"latest {latest} ({age} days old)"

    # 7. Gaps: missing days make *_gained cover several days (handled, but worth knowing).
    gaps = con.execute("""
        SELECT snapshot_date FROM (
            SELECT snapshot_date, snapshot_date - LAG(snapshot_date) OVER (ORDER BY snapshot_date) AS gap
            FROM (SELECT DISTINCT snapshot_date FROM stg_videos)) WHERE gap > 1""").fetchall()
    yield ("No missing snapshot days", "PASS" if not gaps else "WARN",
           "continuous" if not gaps else f"gap before {', '.join(str(g[0]) for g in gaps)}")

    # 8. Volume anomaly: tracked video count should move slowly (new uploads in,
    #    ones aging past 12 months out). A big jump usually means a broken run.
    counts = con.execute("SELECT snapshot_date, COUNT(*) FROM stg_videos GROUP BY 1 ORDER BY 1").fetchall()
    jumps = [(d, prev, n) for (_, prev), (d, n) in zip(counts, counts[1:]) if prev and abs(n - prev) / prev > MAX_ROWCOUNT_CHANGE]
    yield (f"Row count change <= {MAX_ROWCOUNT_CHANGE:.0%} day over day", "PASS" if not jumps else "WARN",
           f"{len(counts)} day(s) checked" if not jumps else "; ".join(f"{d}: {p} -> {n}" for d, p, n in jumps))

    # 9. Policy: nothing may be stored for 30 days or more (YouTube API policy III.E.4).
    #    A day dated D must be gone on D + 30 (same rule as ingest/retention.py).
    oldest = one(con, "SELECT MIN(snapshot_date) FROM stg_videos")
    too_old = (today - oldest).days >= RETENTION_DAYS
    yield (f"No data {RETENTION_DAYS}+ days old (API policy)", "FAIL" if too_old else "PASS",
           f"oldest snapshot {oldest} ({(today - oldest).days} days old)")

    # 10. Length groups need a duration. Only upcoming or live videos should lack one.
    n, total = con.execute("""SELECT COALESCE(SUM((duration_sec = 0 AND live_broadcast_content NOT IN ('upcoming', 'live'))::INT), 0),
                                     COUNT(*) FROM dim_video""").fetchone()
    yield ("Video length is known", "PASS" if n <= total * 0.01 else "WARN",
           f"{n} of {total} published videos have no length")

    # 11. Marts respect the policy grain: no mart may lack channel_id (cross-channel totals).
    bad = con.execute("""
        SELECT table_name FROM information_schema.tables t
        WHERE table_name LIKE 'mart_%' AND NOT EXISTS (
            SELECT 1 FROM information_schema.columns c
            WHERE c.table_name = t.table_name AND c.column_name = 'channel_id')""").fetchall()
    yield ("Every mart is at channel grain (API policy)", "PASS" if not bad else "FAIL",
           "ok" if not bad else ", ".join(b[0] for b in bad))

    # 12. "Untracked older catalog" views (channel total gain minus tracked videos) should
    #     not be negative. YouTube updates channel and video totals on different schedules,
    #     so single days can be off; a WARN tells the dashboard reader to look at a few days.
    neg = con.execute("""
        SELECT brand || ' ' || snapshot_date FROM mart_channel_views_split
        WHERE segment = 'Untracked older catalog' AND views_gained < 0 ORDER BY snapshot_date""").fetchall()
    yield ("Untracked catalog views not negative", "PASS" if not neg else "WARN",
           "ok" if not neg else f"{len(neg)} channel-day(s), e.g. " + "; ".join(n[0] for n in neg[:3]))


def run(con, today=None):
    today = today or datetime.now(timezone.utc).date()
    rows = list(checks(con, today))
    df = pd.DataFrame(rows, columns=["check", "status", "detail"])
    con.register("v_df", df)
    con.execute("CREATE OR REPLACE TABLE meta_validation AS SELECT ?::TIMESTAMP AS checked_at_utc, * FROM v_df",
                [datetime.now(timezone.utc).replace(tzinfo=None)])
    con.unregister("v_df")

    width = max(len(r[0]) for r in rows)
    print("Validation report")
    for check, status, detail in rows:
        print(f"  [{status:4}] {check:{width}}  {detail}")
    fails = (df["status"] == "FAIL").sum()
    warns = (df["status"] == "WARN").sum()
    print(f"\n{len(df)} checks: {len(df) - fails - warns} pass, {warns} warn, {fails} fail")

    REPORT_PATH.write_text(
        f"# Validation report\n\nChecked {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC\n\n"
        "| Status | Check | Detail |\n|---|---|---|\n"
        + "".join(f"| {s} | {c} | {d} |\n" for c, s, d in rows))
    return fails == 0


if __name__ == "__main__":
    if not DB_PATH.exists():
        sys.exit("No warehouse yet. Run: python warehouse/build.py")
    sys.exit(0 if run(duckdb.connect(str(DB_PATH))) else 1)
