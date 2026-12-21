"""Checks the views-gained rules in warehouse/sql on a tiny made-up dataset.

Run from the repo root:  python -m unittest tests.test_facts
"""

import unittest
from pathlib import Path

import duckdb
import pandas as pd

SQL_DIR = Path(__file__).resolve().parents[1] / "warehouse" / "sql"
RUNS = {"2026-01-01": "2026-01-01T12:00:00+00:00",
        "2026-01-02": "2026-01-02T12:00:00+00:00",
        "2026-01-03": "2026-01-03T18:00:00+00:00"}   # 30 hours after the previous run


def video(day, vid, published, views, likes=1):
    return {"snapshot_date": day, "snapshot_ts_utc": RUNS[day], "video_id": vid, "channel_id": "C",
            "title": vid, "published_at": published, "duration_iso": "PT5M", "definition": "hd",
            "caption": "false", "category_id": "1", "tags": None, "default_audio_language": None,
            "live_broadcast_content": "none", "has_shorts_hashtag": False, "embed_width": 1138,
            "embed_height": 640, "view_count": views, "like_count": likes, "comment_count": 0,
            "is_pinned_top": False, "in_lookback": True}


class ViewsGained(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        old, new = "2025-12-01T00:00:00Z", "2026-01-02T20:00:00Z"
        videos = pd.DataFrame([
            video("2026-01-01", "steady", old, 1000), video("2026-01-02", "steady", old, 1100),
            video("2026-01-03", "steady", old, 1400),
            video("2026-01-03", "new", new, 500, likes=None),      # published between two runs
            video("2026-01-03", "late_pin", old, 9000),            # old video, first tracked today
        ])
        channels = pd.DataFrame([{
            "snapshot_date": d, "snapshot_ts_utc": ts, "channel_id": "C", "brand": "B", "title": "B",
            "custom_url": None, "country": "US", "channel_published_at": "2010-01-01T00:00:00Z",
            "uploads_playlist_id": "U", "subscriber_count": 1, "hidden_subscriber_count": False,
            "view_count": total, "video_count": 3}
            for (d, ts), total in zip(RUNS.items(), [20000, 20100, 21000])])
        config = pd.DataFrame([{"channel_id": "C", "brand": "B", "handle": "@b", "uploads_playlist_id": "U"}])
        cls.con = duckdb.connect()
        cls.con.execute("SET TimeZone = 'UTC'")
        for name, df in [("raw_videos", videos), ("raw_channels", channels), ("config_channels", config)]:
            cls.con.register("df", df)
            cls.con.execute(f"CREATE TABLE {name} AS SELECT * FROM df")
            cls.con.unregister("df")
        for f in sorted(SQL_DIR.glob("*.sql")):
            cls.con.execute(f.read_text())

    @classmethod
    def tearDownClass(cls):
        cls.con.close()

    def row(self, sql):
        return self.con.execute(sql).fetchone()

    def fact(self, vid, cols):
        return self.row(f"SELECT {cols} FROM fact_video_daily WHERE video_id = '{vid}' AND snapshot_date = '2026-01-03'")

    def test_new_release_counts_from_zero(self):
        self.assertEqual(self.fact("new", "views_gained, days_since_prev_snapshot, is_first_snapshot"), (500, 1, True))

    def test_hidden_likes_stay_null(self):
        self.assertEqual(self.fact("new", "likes_gained"), (None,))

    def test_old_video_first_seen_stays_unknown(self):
        self.assertEqual(self.fact("late_pin", "views_gained, days_since_prev_snapshot"), (None, None))

    def test_first_tracked_day_has_no_gain(self):
        self.assertEqual(self.row("SELECT COUNT(views_gained) FROM fact_video_daily WHERE snapshot_date = '2026-01-01'"), (0,))

    def test_split_adds_up_to_channel_total(self):
        split = dict(self.con.execute("SELECT segment, views_gained FROM mart_channel_views_split "
                                      "WHERE snapshot_date = '2026-01-03'").fetchall())
        self.assertEqual(split["New release (0-30 days)"], 500)
        self.assertEqual(split["Untracked older catalog"], 100)   # 900 total - 300 steady - 500 new
        self.assertEqual(sum(split.values()), 900)

    def test_daily_average_uses_real_hours(self):
        gained, avg = self.row("SELECT views_gained_7d, avg_daily_views_7d FROM mart_video_movers WHERE video_id = 'steady'")
        self.assertEqual(gained, 400)
        self.assertAlmostEqual(avg, 400 / (54 / 24))              # 24 h + 30 h


if __name__ == "__main__":
    unittest.main()
