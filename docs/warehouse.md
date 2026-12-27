# Warehouse design

How raw API snapshots become dashboard tables, and why it's built this way.
Column-level detail is in [data_dictionary.md](data_dictionary.md).

## Data flow

```mermaid
flowchart LR
    subgraph Cloud["GitHub Actions (daily, from 07:17 UTC, with backups)"]
        S[snapshot.py] --> A[(Artifact<br/>auto-deleted after 30 days)]
    end
    YT[YouTube Data API v3] --> S
    A -->|pull_artifacts.py| R[(data/raw/<br/>daily Parquet)]
    YT -. local test runs .-> L[snapshot.py] --> R
    R --> B[build.py]
    subgraph W["data/warehouse.duckdb (rebuilt every time)"]
        ST[01 staging<br/>stg_videos, stg_channels] --> D[02 dims<br/>dim_channel, dim_video, dim_date]
        D --> F[03 facts<br/>fact_video_daily, fact_channel_daily]
        F --> M[04 marts<br/>mart_*]
    end
    B --> ST
    M --> V[validate.py<br/>13 checks]
    V -->|only if all pass| E[export.py<br/>exports/*.csv]
    E --> T[Tableau Public<br/>5-page dashboard]
```

## How to run

```bash
source .venv/bin/activate
python warehouse/build.py --pull     # download cloud snapshots, rebuild, validate, export
python warehouse/build.py            # same, from what's already in data/raw/
python warehouse/validate.py         # re-run checks on the existing warehouse
python warehouse/export.py           # re-write exports/ from the existing warehouse
```

`build.py` first deletes raw days that reached the 30-day limit (`ingest/retention.py`; downloaded snapshots need this too, since only the cloud job ran it before). It exits with code 1 if any check FAILS, and in that case `exports/` is **not** updated, so Tableau never gets data that failed validation.

To explore the data, open a SQL shell: `duckdb data/warehouse.duckdb` (needs the DuckDB CLI), or use Python:
```python
import duckdb; con = duckdb.connect("data/warehouse.duckdb", read_only=True)
con.sql("SELECT * FROM mart_video_first_n_days WHERE brand = 'Marvel Entertainment' ORDER BY rank_day_7_in_channel").show()
```

## Layers and why

| Layer | Job | Design choice |
|---|---|---|
| **Raw** (`data/raw/`) | Exactly what the API returned, one folder per UTC day | Parquet: typed, compressed (~0.7 MB/day). A same-day re-run overwrites its folder, so runs are idempotent. Purged after 30 days (API policy). |
| **Staging** (`01_staging.sql`) | Types and parsing only: ISO 8601 durations → seconds, timestamps → UTC | No dedup or business rules, so data problems surface in validation instead of being hidden. |
| **Dimensions** (`02_dims.sql`) | Descriptive attributes, one row per entity | Taken from the latest snapshot (titles can change). Grouping rules (length group, title features) live here, so they're defined once. |
| **Facts** (`03_facts.sql`) | Daily measurements | The API only gives lifetime totals, so daily activity = `LAG()` difference between consecutive snapshots. Gaps are labeled, not hidden. |
| **Marts** (`04_marts.sql`) | Small tables shaped for each dashboard page | Pre-aggregated, so Tableau reads hundreds of rows instead of scanning the fact table. Each metric is defined once in SQL. |
| **Exports** (`export.py`) | CSVs of the marts, `dim_channel`, `dim_date` and the `meta_*` tables | Facts and `dim_video` aren't exported: the marts carry what the dashboard needs, and less API data leaves the warehouse. Old CSVs are deleted before each export. |

**Star schema:** `fact_video_daily` → `dim_video` → `dim_channel`, and `fact_*` → `dim_date` on `snapshot_date = date_key`. The marts are denormalized (brand and title copied in) so each dashboard sheet needs a single table.

**Why rebuild instead of updating in place:** the warehouse is a pure function of the raw files, so it can't drift. A rebuild takes seconds at this size, and it guarantees data purged under the 30-day rule disappears from the warehouse too.

**Why a cloud copy wins only when newer:** when a day exists both locally and in a cloud artifact, `pull_artifacts.py` keeps whichever has the later snapshot timestamp (the more recent observation of that day).

## Validation checks

Run after every build (13 checks). FAIL stops the build (exit code 1); WARN is printed for review. The test suite was checked by planting bad data in a copy of the warehouse: duplicates, a missing channel, a 58-day-old snapshot, stale data, negative deltas and a cross-channel mart were all caught.

| # | Check | Level | Why |
|---|---|---|---|
| 1 | No duplicate (video_id, snapshot_date) | FAIL | Duplicates would double-count views |
| 2 | No duplicate (channel_id, snapshot_date) | FAIL | Same, for channels |
| 3 | No NULL keys in videos | FAIL | Rows without keys can't be joined |
| 4 | Every video maps to a known channel | FAIL | Orphans would vanish from brand views |
| 5 | Every channel present in every snapshot | FAIL | A missing channel means a partly failed run |
| 6 | No negative daily deltas | WARN | YouTube sometimes removes spam views; flagged, kept as-is |
| 7 | Latest snapshot ≤ 1 day old | FAIL | The daily job may have stopped |
| 8 | No missing snapshot days | WARN | Gaps make *_gained cover several days (labeled via days_since_prev_snapshot) |
| 9 | Row count change ≤ 20% day over day | WARN | Sudden jumps usually mean a broken run |
| 10 | No data 30+ days old (a day dated D must be gone on D + 30) | FAIL | YouTube API policy III.E.4 |
| 11 | Video length is known for ≥ 99% of published videos | WARN | Length groups depend on it |
| 12 | Every mart has channel_id | FAIL | API policy: no cross-channel totals |
| 13 | "Untracked older catalog" views not negative | WARN | Channel and video totals update at different times; tells the reader to look across days |

## Known limitations

- **No early-day data for older videos.** Videos published before tracking started (2026-11-25) only have later day-N values. Early-day analysis improves as new releases come in.
- **30-day window.** The 30-day storage limit caps the time series at 30 days, so day-28 views are rare. This is a policy constraint, not a bug.
- **Rounded subscriber counts.** YouTube rounds to 3 significant figures, so `subscribers_gained` moves in steps.
- **Videos are grouped by length, not type.** The API has no Shorts flag, and guessing a type is against YouTube's policy guide. See the data dictionary.
- **Public stats only.** There's no watch time, traffic source, audience or revenue data (owner-only, via the YouTube Analytics API). See `docs/youtube_schema_notes.md` (Phase 6).
- **Lifetime views depend on age.** The format, title and timing marts restrict to videos 7–365 days old and offer `avg_views_day_7` as the age-controlled comparison.
