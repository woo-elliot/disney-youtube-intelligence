"""Daily snapshot: channel stats + video stats for every tracked channel.

Each run writes one day's files:
    data/raw/YYYY-MM-DD/channels.parquet
    data/raw/YYYY-MM-DD/videos.parquet
and appends one line to data/raw/run_log.csv.

Running it twice on the same UTC day overwrites that day's files rather than
adding duplicates. Day-over-day differences between snapshots are what later
become "daily views" in the warehouse (the API only gives lifetime totals).

Which videos are tracked:
  * every video published in the last LOOKBACK_DAYS (default 365, see --lookback-days)
  * plus each channel's all-time top 50 by views, picked once on the first run and
    saved to data/raw/pinned_top_videos.csv (re-pick with --repin)

Why the uploads playlist and not search.list: listing a channel's uploads costs
1 unit per 50 videos; search.list costs 100 units per call.

Usage:
    python ingest/snapshot.py                     # normal daily run
    python ingest/snapshot.py --repin             # full pass to re-pick the top 50s
"""

import argparse
import csv
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from youtube_client import YouTubeAPIError, YouTubeClient  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "channels.yaml"
RAW_DIR = ROOT / "data" / "raw"
PINNED_PATH = RAW_DIR / "pinned_top_videos.csv"
RUN_LOG_PATH = RAW_DIR / "run_log.csv"

TOP_N_PINNED = 50

# YouTube API Developer Policies III.E.4.b/d: public ("Non-Authorized") API data,
# statistics included, may not be stored for more than 30 days. Every run deletes
# local raw files older than this, so the policy is enforced by the code, not by memory.
RETENTION_DAYS = 30
BATCH = 50  # API maximum ids per channels.list / videos.list call


def load_channels():
    cfg = yaml.safe_load(CONFIG_PATH.read_text())
    return [c for c in cfg["channels"] if c.get("status") == "ok"]


def chunks(items, size=BATCH):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def to_int(value):
    """Stats arrive as strings, and are missing when hidden (e.g. likes turned off)."""
    return int(value) if value is not None else None


# ---------- channels ----------

def fetch_channel_stats(client, channels, snapshot_date, run_ts):
    rows = []
    ids = [c["channel_id"] for c in channels]
    brand_of = {c["channel_id"]: c["brand"] for c in channels}
    for batch in chunks(ids):
        data = client.get("channels", part="snippet,statistics,contentDetails", id=",".join(batch))
        for ch in data.get("items", []):
            st = ch.get("statistics", {})
            rows.append({
                "snapshot_date": snapshot_date,
                "snapshot_ts_utc": run_ts,
                "channel_id": ch["id"],
                "brand": brand_of.get(ch["id"]),
                "title": ch["snippet"].get("title"),
                "custom_url": ch["snippet"].get("customUrl"),
                "country": ch["snippet"].get("country"),
                "channel_published_at": ch["snippet"].get("publishedAt"),
                "uploads_playlist_id": ch["contentDetails"]["relatedPlaylists"]["uploads"],
                # YouTube rounds public subscriber counts to 3 significant figures.
                "subscriber_count": to_int(st.get("subscriberCount")),
                "hidden_subscriber_count": st.get("hiddenSubscriberCount"),
                "view_count": to_int(st.get("viewCount")),
                "video_count": to_int(st.get("videoCount")),
            })
    return rows


# ---------- video discovery ----------

def list_upload_ids(client, playlist_id, cutoff=None):
    """Return [(video_id, published_at)] from a channel's uploads playlist.

    The uploads playlist comes back newest first. With a cutoff we stop once an
    entire page is older than it, instead of paging through 10,000+ old videos
    every day. Checking the whole page (not the first old item) tolerates the
    occasional out-of-order entry.
    """
    out, params = [], {"part": "contentDetails", "playlistId": playlist_id, "maxResults": 50}
    while True:
        data = client.get("playlistItems", **params)
        page = [(i["contentDetails"]["videoId"], i["contentDetails"].get("videoPublishedAt"))
                for i in data.get("items", [])]
        out.extend(page)
        token = data.get("nextPageToken")
        if not token:
            break
        if cutoff and page and all(p is not None and p < cutoff for _, p in page):
            break
        params["pageToken"] = token
    return out


# ---------- video stats ----------

def fetch_video_stats(client, video_ids, snapshot_date, run_ts):
    rows = []
    for batch in chunks(video_ids):
        # part=player with maxHeight makes the API return the embed player's width and
        # height, which follow the video's aspect ratio (360x640 = vertical, 1138x640 =
        # widescreen). That is the best official signal for "is this a Short", since the
        # API has no Shorts flag. Extra parts don't change the 1-unit cost of videos.list.
        data = client.get("videos", part="snippet,statistics,contentDetails,player",
                          id=",".join(batch), maxHeight=640)
        # Private or deleted videos are simply absent from the response.
        for v in data.get("items", []):
            sn, st, cd = v["snippet"], v.get("statistics", {}), v.get("contentDetails", {})
            pl = v.get("player", {})
            rows.append({
                "snapshot_date": snapshot_date,
                "snapshot_ts_utc": run_ts,
                "video_id": v["id"],
                "channel_id": sn.get("channelId"),
                "title": sn.get("title"),
                # Only a flag, not the full description: descriptions were ~70% of the
                # file size, and the warehouse only needs them for the Shorts heuristic.
                "has_shorts_hashtag": "#shorts" in f"{sn.get('title', '')} {sn.get('description', '')}".lower(),
                "published_at": sn.get("publishedAt"),
                "duration_iso": cd.get("duration"),     # e.g. PT2M31S, parsed in staging
                "definition": cd.get("definition"),
                "caption": cd.get("caption"),
                "category_id": sn.get("categoryId"),
                "tags": "|".join(sn.get("tags", [])) or None,
                "default_audio_language": sn.get("defaultAudioLanguage"),
                "live_broadcast_content": sn.get("liveBroadcastContent"),
                "embed_width": to_int(pl.get("embedWidth")),
                "embed_height": to_int(pl.get("embedHeight")),
                "view_count": to_int(st.get("viewCount")),
                "like_count": to_int(st.get("likeCount")),
                "comment_count": to_int(st.get("commentCount")),
            })
    return rows


# ---------- pinned top 50 ----------

def pick_top_videos(client, channels, snapshot_date, run_ts):
    """Full pass over every upload, once, to find each channel's all-time top N."""
    pinned = []
    for c in channels:
        ids = [vid for vid, _ in list_upload_ids(client, c["uploads_playlist_id"])]
        stats = fetch_video_stats(client, ids, snapshot_date, run_ts)
        top = sorted(stats, key=lambda r: r["view_count"] or 0, reverse=True)[:TOP_N_PINNED]
        pinned += [{"channel_id": c["channel_id"], "video_id": r["video_id"],
                    "view_count_at_pin": r["view_count"], "pinned_date": snapshot_date} for r in top]
        print(f"  pinned top {len(top)} for {c['brand']} (scanned {len(ids)} uploads)")
    pd.DataFrame(pinned).to_csv(PINNED_PATH, index=False)
    return pinned


# ---------- retention ----------

def purge_expired(today):
    """Delete snapshot folders and comment files older than RETENTION_DAYS."""
    import shutil
    oldest_allowed = today - timedelta(days=RETENTION_DAYS)
    removed = []
    for path in list(RAW_DIR.iterdir()) + list((RAW_DIR / "comments").glob("*.parquet")):
        name = path.stem if path.is_file() else path.name
        try:
            day = datetime.strptime(name, "%Y-%m-%d").date()
        except ValueError:
            continue  # not a dated file (run_log.csv, pinned list, ...)
        if day < oldest_allowed:
            shutil.rmtree(path) if path.is_dir() else path.unlink()
            removed.append(name)
    return removed


# ---------- run log ----------

def append_run_log(row):
    new_file = not RUN_LOG_PATH.exists()
    with RUN_LOG_PATH.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        if new_file:
            w.writeheader()
        w.writerow(row)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lookback-days", type=int, default=365)
    ap.add_argument("--repin", action="store_true", help="re-pick each channel's all-time top 50")
    args = ap.parse_args()

    now = datetime.now(timezone.utc)
    snapshot_date = now.date().isoformat()
    run_ts = now.isoformat(timespec="seconds")
    cutoff = (now - timedelta(days=args.lookback_days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    client = YouTubeClient()  # raises immediately if the key is missing
    channels = load_channels()
    errors = []
    RAW_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Channel-level stats (all 10 channels fit in one call).
    channel_rows = fetch_channel_stats(client, channels, snapshot_date, run_ts)

    # 2. Pinned all-time top 50s (full pass on the first run or when asked).
    mode = "daily"
    # Also re-pick when a channel was added to the config after the list was made.
    stale = PINNED_PATH.exists() and bool(
        {c["channel_id"] for c in channels} - set(pd.read_csv(PINNED_PATH)["channel_id"]))
    if args.repin or not PINNED_PATH.exists() or stale:
        mode = "full_repin"
        print("Picking all-time top videos (full pass over every upload)...")
        pick_top_videos(client, channels, snapshot_date, run_ts)
    pinned = pd.read_csv(PINNED_PATH)
    # Ignore pins for channels no longer in the config (e.g. after removing a channel).
    pinned_ids = set(pinned[pinned["channel_id"].isin({c["channel_id"] for c in channels})]["video_id"])

    # 3. Recent uploads within the lookback window.
    recent_ids = set()
    for c in channels:
        try:
            for vid, published in list_upload_ids(client, c["uploads_playlist_id"], cutoff):
                if published and published >= cutoff:
                    recent_ids.add(vid)
        except YouTubeAPIError as exc:
            if exc.reason in {"quotaExceeded", "keyInvalid", "dailyLimitExceeded"}:
                raise  # no point continuing
            errors.append(f"{c['brand']}: {exc}")

    # 4. Stats for every tracked video, 50 per call.
    video_ids = sorted(recent_ids | pinned_ids)
    video_rows = fetch_video_stats(client, video_ids, snapshot_date, run_ts)
    for r in video_rows:
        r["is_pinned_top"] = r["video_id"] in pinned_ids
        r["in_lookback"] = r["video_id"] in recent_ids

    # 5. Write the day's files (overwrite = idempotent re-runs).
    day_dir = RAW_DIR / snapshot_date
    day_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(channel_rows).to_parquet(day_dir / "channels.parquet", index=False)
    pd.DataFrame(video_rows).to_parquet(day_dir / "videos.parquet", index=False)

    purged = purge_expired(now.date())
    missing = len(video_ids) - len(video_rows)  # private/deleted since discovery
    append_run_log({
        "run_ts_utc": run_ts,
        "snapshot_date": snapshot_date,
        "mode": mode,
        "lookback_days": args.lookback_days,
        "channels_processed": len(channel_rows),
        "videos_requested": len(video_ids),
        "videos_returned": len(video_rows),
        "api_calls": client.calls,
        "quota_units_est": client.quota_used,
        "purged_days": len(purged),
        "error_count": len(errors),
        "errors": " | ".join(errors),
    })

    print(f"{snapshot_date} [{mode}]: {len(channel_rows)} channels, {len(video_rows)} videos "
          f"({len(recent_ids)} recent, {len(pinned_ids)} pinned, {missing} unavailable). "
          f"{client.calls} calls, ~{client.quota_used} quota units.")
    if errors:
        print("ERRORS:\n  " + "\n  ".join(errors))
        sys.exit(1)  # makes the GitHub Actions run show red


if __name__ == "__main__":
    main()
