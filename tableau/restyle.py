"""Give the saved dashboard workbook its 2026-12 look, without touching layout or logic.

    python tableau/restyle.py              # rewrites tableau/disney_youtube_starter.twb (backup first)
    python tableau/restyle.py IN OUT       # or any copy

Why a script on the saved .twb, not make_starter_workbook.py: the workbook was polished by hand in
Tableau after the generator built it, and re-generating would lose that work.

The look matches the hosted "Ask the data" page (app/streamlit_app.py): cream page, white cards
with a thin ink outline, Georgia titles, a small coral Courier "kicker" over each page title, big
serif numbers, and a brighter blue / coral pair in the slots the old blue / orange held (same
meaning on every page: slot 1 = long-form / new releases / selected, slot 2 = Shorts / top 50).
Only fonts that Tableau Public renders on the web are used (Georgia, Courier New, Tableau's own).
Running it twice is safe: every replacement looks for the old value.
"""
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / "tableau" / "disney_youtube_starter.twb"

INK, MUTED, CREAM, CORAL = "#1B1B1F", "#6E6A63", "#FAF6EE", "#FF5A36"
KICKER = "DISNEY ON YOUTUBE  ·  PUBLIC STATS  ·  ≤30 DAYS"

COLORS = {  # old -> new (palette slots and their ramps; status colors and grays stay)
    "#257de0": "#2F6BFF", "#f47230": CORAL,
    "#dcebfb": "#E4EAFF", "#8dbdf0": "#A9BBFF", "#174f8f": "#1F3FCC",
    "#fde6d5": "#FFE3DB", "#f8ab7a": "#FFA48F", "#a8461a": "#B3260B",
    "#f4f5f7": CREAM, "#191919": INK, "#6b6b6b": MUTED, "#666666": MUTED,
}


# Row lists that Tableau squeezes to fit their card ("Entire view"). "Fit width" keeps normal row
# height, so a list that doesn't fit gets a scroll bar instead of overlapping labels.
SCROLL_SHEETS = ["P1 · Channel tiles", "P3 · Title features", "P5 · Retention timeline"]
# Short lists that left half their card empty: "Entire view" stretches the rows to fill it.
FILL_SHEETS = ["P5 · Validation checks"]
# Big-number tiles that also carry a title: 24 pt cut the numbers off, so only page 1's tiles get 24.
SMALL_KPI_SHEETS = ["P4 · KPI: views gained", "P5 · KPI tiles"]
NAV_BUTTON_PX = 236   # 5 buttons across the ~1192 px nav bar (was 156: the right 40% sat empty)


def restyle(t):
    # 1. page titles: kicker line + big Georgia title
    t = re.sub(r"<run bold='true' fontcolor='#191919' fontsize='18'>([^<]*)</run>",
               lambda m: (f"<run fontcolor='{CORAL}' fontname='Courier New' fontsize='8' bold='true'>{KICKER}</run>"
                          f"<run>Æ&#10;</run><run fontcolor='{INK}' fontname='Georgia' fontsize='22'>{m.group(1)}</run>"), t)
    # 2. chart titles: Georgia, regular weight
    t = t.replace("<run bold='true' fontcolor='#191919' fontsize='13'>",
                  f"<run fontcolor='{INK}' fontname='Georgia' fontsize='14'>")
    # 3. big-number tiles: serif, larger, not bold
    t = re.sub(r"<format attr='font-size' value='20' />(\s*)<format attr='font-weight' value='bold' />",
               r"<format attr='font-size' value='24' />\1<format attr='font-family' value='Georgia' />", t)
    # 4. cards: white zones with a margin get a thin ink outline
    def card(m):
        z = m.group(0)
        if "value='#ffffff'" in z and "attr='margin'" in z:
            z = z.replace("<format attr='border-color' value='#000000' />", f"<format attr='border-color' value='{INK}' />")
            z = z.replace("<format attr='border-style' value='none' />", "<format attr='border-style' value='solid' />")
            z = z.replace("<format attr='border-width' value='0' />", "<format attr='border-width' value='1' />")
        return z
    t = re.sub(r"<zone-style>.*?</zone-style>", card, t, flags=re.S)
    # 5. long row lists scroll instead of squeezing
    for name in SCROLL_SHEETS:
        t = re.sub(rf"(<viewpoint name='{re.escape(name)}'>\s*<zoom type=)'entire-view'", r"\1'fit-width'", t)
    # 6. nav buttons span the bar
    t = re.sub(r"<zone fixed-size='\d+'( h='\d+' id='\d+' is-fixed='true' type-v2='dashboard-object') w='\d+'",
               lambda m: f"<zone fixed-size='{NAV_BUTTON_PX}'{m.group(1)} w='{round(NAV_BUTTON_PX / 1200 * 100000)}'", t)
    # 7. short lists fill their card
    for name in FILL_SHEETS:
        t = re.sub(rf"(<viewpoint name='{re.escape(name)}'>\s*<zoom type=)'fit-width'", r"\1'entire-view'", t)
    # 8. titled KPI tiles keep 20 pt
    for name in SMALL_KPI_SHEETS:
        i = t.find(f"<worksheet name='{name}'")
        if i < 0:
            continue
        j = t.index("</worksheet>", i)
        t = t[:i] + re.sub(r"<format attr='font-size' value='24' />(\s*<format attr='font-family' value='Georgia' />)",
                           r"<format attr='font-size' value='20' />\1", t[i:j]) + t[j:]
    # 9. colors (case-insensitive hex)
    for old, new in COLORS.items():
        t = re.sub(re.escape(old), new, t, flags=re.I)
    return t


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else src
    t = src.read_text(encoding="utf-8")
    if dst == src:
        backup = src.with_name(f"{src.stem}.before_restyle_{datetime.now():%Y%m%d_%H%M%S}{src.suffix}")
        shutil.copy2(src, backup)
        print(f"backup: {backup.name}")
    dst.write_text(restyle(t), encoding="utf-8")
    print(f"wrote {dst}")


if __name__ == "__main__":
    main()
