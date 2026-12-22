"""Trending topics and topic search (app/topics.py). No network, no AI; uses the local warehouse read-only."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import duckdb  # noqa: E402
import topics  # noqa: E402

WH = ROOT / "data" / "warehouse.duckdb"


class Phrases(unittest.TestCase):
    def test_filler_brand_and_common_words_dropped(self):
        p = topics.phrases("Marvel Studios' Avengers: Doomsday | Official Trailer | In Theaters December 18",
                           topics._brand_words("Marvel Entertainment"))
        self.assertIn("avengers doomsday", p)
        for bad in ("official trailer", "theaters", "marvel", "studios' avengers", "december"):
            self.assertNotIn(bad, p)

    def test_common_single_word_is_not_a_topic_but_a_name_is(self):
        p = topics.phrases("Family Night with Grogu", topics._brand_words("Star Wars"))
        self.assertNotIn("family", p)
        self.assertIn("grogu", p)


@unittest.skipUnless(WH.exists(), "no local warehouse")
class OnWarehouse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con = duckdb.connect(str(WH), read_only=True)

    def test_trending_is_one_channel_sorted_and_merged(self):
        brand = self.con.execute("SELECT brand FROM mart_video_movers GROUP BY 1 ORDER BY count(*) DESC LIMIT 1").fetchone()[0]
        hot = topics.trending(self.con, brand, "Last 7 days")
        self.assertTrue(hot)
        gains = [h["views_gained"] for h in hot]
        self.assertEqual(gains, sorted(gains, reverse=True))
        self.assertTrue(all(h["videos"] >= topics.MIN_VIDEOS for h in hot))
        names = [h["topic"].lower() for h in hot]
        self.assertEqual(len(names), len(set(names)))

    def test_search_lists_channels_alphabetically_and_is_injection_safe(self):
        found = topics.search(self.con, "the")
        brands = [f["brand"] for f in found]
        self.assertEqual(brands, sorted(brands))
        for f in found:
            g = [v["views_gained"] for v in f["top"]]
            self.assertEqual(g, sorted(g, reverse=True))
        self.assertEqual(topics.search(self.con, "x"), [])                     # too short
        self.assertEqual(topics.search(self.con, "zzq'; DROP TABLE dim_video; --"), [])
        self.assertEqual(topics.search(self.con, "%_%"), [])                   # no wildcard matching


if __name__ == "__main__":
    unittest.main()
