"""Guards for the YouTube API policy rules that are easy to break by accident."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class PolicyTests(unittest.TestCase):
    def test_workbook_has_no_preview_pictures(self):
        """Tableau embeds page previews (with YouTube numbers) on save. Git history would keep them forever."""
        for path in (ROOT / "tableau").glob("*.twb"):
            if ".before_restyle_" in path.name:   # local backups, git-ignored
                continue
            self.assertNotIn("<thumbnail", path.read_text(encoding="utf-8"),
                             f"{path.name}: run  python tableau/strip_previews.py  before committing")

    def test_video_type_is_not_guessed(self):
        for path in (ROOT / "warehouse" / "sql").glob("*.sql"):
            sql = re.sub(r"--.*", "", path.read_text(encoding="utf-8"))
            self.assertNotRegex(sql, r"content_type|is_short", path.name)

    def test_app_shows_terms_before_features(self):
        app = (ROOT / "app" / "streamlit_app.py").read_text(encoding="utf-8")
        self.assertLess(app.index("\nrequire_agreement()"), app.index("\ninfo = refresh_data()"))
        for link in ("https://www.youtube.com/t/terms", "http://www.google.com/policies/privacy"):
            self.assertIn(link, app)


if __name__ == "__main__":
    unittest.main()
