"""Pull top-level comments for a selected set of videos (input to the Phase 5 LLM classifier).

Selection (from the latest snapshot): the most-viewed trailers/teasers published in the
last --days days, topped up with the most-viewed recent videos if there are too few.

Privacy: we store comment text, likes and dates only. Commenter names and channel
IDs are dropped on purpose because the analysis doesn't need them.

Output: data/raw/comments/YYYY-MM-DD.parquet (re-running the same day overwrites it).
Cost:   1 unit per 100 comments, about 60 units for 30 videos x 200 comments.

Usage:  python ingest/comments.py [--videos 30] [--per-video 200] [--days 180]
"""

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from youtube_client import YouTubeAPIError, YouTubeClient  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
OUT_DIR = RAW_DIR / "comments"

TRAILER_PATTERN = r"\b(?:trailer|teaser)\b"


def latest_videos():
    days = sorted(p for p in RAW_DIR.iterdir() if p.is_dir() and p.name[:2] == "20")
    if not days:
        sys.exit("No snapshot found. Run ingest/snapshot.py first.")
    return pd.read_parquet(days[-1] / "videos.parquet")


def select_videos(df, n, days):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    recent = df[(df["published_at"] >= cutoff) & (df["comment_count"].fillna(0) > 0)]
    recent = recent.sort_values("view_count", ascending=False)
    trailers = recent[recent["title"].str.contains(TRAILER_PATTERN, case=False, regex=True)]
    picked = pd.concat([trailers.head(n), recent]).drop_duplicates("video_id").head(n)
    return picked[["video_id", "channel_id", "title", "view_count"]]


def fetch_comments(client, video_id, limit):
    rows, params = [], {"part": "snippet", "videoId": video_id, "order": "relevance",
                        "textFormat": "plainText", "maxResults": 100}
    while len(rows) < limit:
        data = client.get("commentThreads", **params)
        for t in data.get("items", []):
            top = t["snippet"]["topLevelComment"]
            s = top["snippet"]
            rows.append({
                "comment_id": top["id"],
                "video_id": video_id,
                "text": s.get("textOriginal") or s.get("textDisplay"),
                "like_count": s.get("likeCount"),
                "reply_count": t["snippet"].get("totalReplyCount"),
                "published_at": s.get("publishedAt"),
                "updated_at": s.get("updatedAt"),
                # Deliberately NOT stored: authorDisplayName, authorChannelId, authorProfileImageUrl
            })
        token = data.get("nextPageToken")
        if not token:
            break
        params["pageToken"] = token
    return rows[:limit]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--videos", type=int, default=30)
    ap.add_argument("--per-video", type=int, default=200)
    ap.add_argument("--days", type=int, default=180, help="only videos published in this window")
    args = ap.parse_args()

    client = YouTubeClient()
    picked = select_videos(latest_videos(), args.videos, args.days)
    fetched_date = datetime.now(timezone.utc).date().isoformat()

    all_rows, skipped = [], []
    for v in picked.itertuples():
        try:
            rows = fetch_comments(client, v.video_id, args.per_video)
        except YouTubeAPIError as exc:
            if exc.reason in {"commentsDisabled", "videoNotFound", "forbidden"} and exc.status in (403, 404):
                skipped.append(f"{v.video_id} ({exc.reason})")
                continue
            raise
        all_rows += rows
        print(f"  {len(rows):4d} comments  {v.title[:70]}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(all_rows)
    df["fetched_date"] = fetched_date
    df.to_parquet(OUT_DIR / f"{fetched_date}.parquet", index=False)

    print(f"\n{len(df)} comments from {df['video_id'].nunique()} videos -> data/raw/comments/{fetched_date}.parquet; "
          f"~{client.quota_used} quota units.")
    if skipped:
        print("Skipped (comments off / unavailable):", ", ".join(skipped))


if __name__ == "__main__":
    main()
