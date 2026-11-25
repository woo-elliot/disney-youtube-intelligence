"""Download the daily snapshots that GitHub Actions saved as artifacts into data/raw/.

Why this exists: the cloud job stores each day's data as a workflow artifact that
GitHub deletes after 30 days (YouTube API policy III.E.4), never as a git commit.
So the laptop gets the time series by downloading artifacts, not by `git pull`.

Merge rule when a date exists both locally and in an artifact:
    the copy with the LATER snapshot timestamp wins (it is the more recent
    observation of that day). Local test runs therefore never silently replace a
    newer cloud run, and vice versa.

Run logs from each cloud run are merged into data/raw/ci_run_log.csv (deduplicated).

Requires the GitHub CLI, logged in (`gh auth login`). Uses no YouTube quota.
Usage:  python ingest/pull_artifacts.py
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
CI_LOG = RAW_DIR / "ci_run_log.csv"
GH = shutil.which("gh") or str(Path.home() / ".local" / "bin" / "gh")


def gh(*args):
    out = subprocess.run([GH, *args], cwd=ROOT, capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit(f"gh {' '.join(args)} failed:\n{out.stderr.strip()}")
    return out.stdout


def snapshot_ts(day_dir):
    """Timestamp of the run that produced a day folder (None if unreadable)."""
    try:
        return pd.read_parquet(day_dir / "channels.parquet", columns=["snapshot_ts_utc"]).iloc[0, 0]
    except Exception:
        return None


def main():
    repo = gh("repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner").strip()
    artifacts = json.loads(gh("api", f"repos/{repo}/actions/artifacts?per_page=100"))["artifacts"]
    artifacts = [a for a in artifacts if a["name"].startswith("snapshot-") and not a["expired"]]
    print(f"{len(artifacts)} unexpired snapshot artifacts in {repo}")

    added, replaced, kept, logs = [], [], [], []
    with tempfile.TemporaryDirectory() as tmp:
        for a in artifacts:
            run_id = a["workflow_run"]["id"]
            dest = Path(tmp) / str(run_id)
            gh("run", "download", str(run_id), "-n", a["name"], "-D", str(dest))
            if (dest / "run_log.csv").exists():
                logs.append(pd.read_csv(dest / "run_log.csv").assign(ci_run_id=run_id))
            for day in sorted(p for p in dest.iterdir() if p.is_dir() and p.name.startswith("20")):
                local = RAW_DIR / day.name
                if not local.exists():
                    shutil.copytree(day, local); added.append(day.name)
                elif (snapshot_ts(day) or "") > (snapshot_ts(local) or ""):
                    shutil.rmtree(local); shutil.copytree(day, local); replaced.append(day.name)
                else:
                    kept.append(day.name)

    if logs:
        merged = pd.concat(logs + ([pd.read_csv(CI_LOG)] if CI_LOG.exists() else []))
        merged.drop_duplicates(subset=["run_ts_utc"]).sort_values("run_ts_utc").to_csv(CI_LOG, index=False)

    print(f"added {added or '-'} | replaced with newer cloud copy {replaced or '-'} | "
          f"kept newer local copy {kept or '-'}")


if __name__ == "__main__":
    main()
