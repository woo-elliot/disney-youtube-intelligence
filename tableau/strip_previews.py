"""Remove the preview pictures Tableau saves inside the starter workbook.

    python tableau/strip_previews.py

They show YouTube numbers, and anything committed to git is kept forever (30-day rule).
Run it after saving disney_youtube_starter.twb in Tableau. tests/test_policy.py checks it.
"""
import re
from pathlib import Path

TWB = Path(__file__).resolve().parent / "disney_youtube_starter.twb"

if __name__ == "__main__":
    xml = TWB.read_text(encoding="utf-8")
    clean, n = re.subn(r"\n?[ \t]*<thumbnails>.*?</thumbnails>", "", xml, flags=re.S)
    if n:
        TWB.write_text(clean, encoding="utf-8")
    print("removed the preview pictures" if n else "no preview pictures found")
