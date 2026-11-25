"""The 30-day storage rule, defined once and used by every step that touches API data.

YouTube API Developer Policies III.E.4.b/d: public ("Non-Authorized") API data,
statistics included, may not be stored for more than 30 days.

Rule used here (the strict reading): a snapshot dated D is deleted on day D + 30
(UTC), so no copy is ever older than 30 days. It runs:
  * at the start of every snapshot run (ingest/snapshot.py, local and cloud)
  * at the start of every warehouse build (warehouse/build.py), because snapshots
    downloaded from GitHub with pull_artifacts.py land in data/raw/ too and would
    otherwise stay on the laptop
The warehouse and exports/ are rebuilt from data/raw/ every time, so deleting a
raw day also removes it from both.
"""

import shutil
from datetime import date, datetime, timedelta

RETENTION_DAYS = 30


def delete_on(snapshot_day: date) -> date:
    """The UTC day a snapshot must be gone by."""
    return snapshot_day + timedelta(days=RETENTION_DAYS)


def purge_expired(raw_dir, today: date):
    """Delete dated snapshot folders (YYYY-MM-DD) in raw_dir that have reached their delete day.

    Returns the list of deleted day names. Undated files are kept: the run logs hold
    only run metadata, and pinned_top_videos.csv (which has one view count per video)
    is rewritten every week, so it is never more than about 7 days old.
    """
    removed = []
    for path in sorted(raw_dir.iterdir()):
        try:
            day = datetime.strptime(path.stem if path.is_file() else path.name, "%Y-%m-%d").date()
        except ValueError:
            continue
        if today >= delete_on(day):
            shutil.rmtree(path) if path.is_dir() else path.unlink()
            removed.append(path.name)
    return removed
