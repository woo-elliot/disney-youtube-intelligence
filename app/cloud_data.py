"""Keep the hosted app's warehouse current without ever committing YouTube data.

The daily GitHub Actions job saves each snapshot as a workflow artifact that GitHub deletes
after 30 days (YouTube API policy III.E.4). This module downloads the unexpired artifacts
over the GitHub REST API (no `gh` CLI on Streamlit Cloud), unpacks them into data/raw/ with
the same merge rule as ingest/pull_artifacts.py (the later snapshot of a day wins), then runs
warehouse/build.py, which also deletes any day that reached the 30-day limit.

Artifact downloads need a token even for a public repo. Use a fine-grained token with
read-only "Actions" access to this one repository, stored as GITHUB_TOKEN in Streamlit secrets.
"""
import io
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
API = "https://api.github.com"


def _snapshot_ts(day_dir):
    try:
        return str(pd.read_parquet(day_dir / "channels.parquet", columns=["snapshot_ts_utc"]).iloc[0, 0])
    except Exception:
        return ""


def pull_artifacts(repo, token, timeout=60):
    """Download unexpired snapshot-* artifacts into data/raw/. Returns (added, replaced) day lists."""
    s = requests.Session()
    s.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                      "X-GitHub-Api-Version": "2022-11-28"})
    r = s.get(f"{API}/repos/{repo}/actions/artifacts", params={"per_page": 100}, timeout=timeout)
    r.raise_for_status()
    arts = [a for a in r.json()["artifacts"] if a["name"].startswith("snapshot-") and not a["expired"]]

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    added, replaced = [], []
    with tempfile.TemporaryDirectory() as tmp:
        for a in arts:
            z = s.get(a["archive_download_url"], timeout=timeout)
            z.raise_for_status()
            dest = Path(tmp) / str(a["id"])
            zipfile.ZipFile(io.BytesIO(z.content)).extractall(dest)
            for day in sorted(p for p in dest.iterdir() if p.is_dir() and p.name.startswith("20")):
                local = RAW_DIR / day.name
                if not local.exists():
                    shutil.copytree(day, local)
                    added.append(day.name)
                elif _snapshot_ts(day) > _snapshot_ts(local):
                    shutil.rmtree(local)
                    shutil.copytree(day, local)
                    replaced.append(day.name)
    return added, replaced


def build():
    """Rebuild the warehouse (purges expired days, validates). Returns (validation_ok, output)."""
    out = subprocess.run([sys.executable, str(ROOT / "warehouse" / "build.py"), "--no-export"],
                         cwd=ROOT, capture_output=True, text=True)
    return out.returncode == 0, (out.stdout + out.stderr)[-4000:]
