"""Give the saved dashboard workbook its 2026-12 look, without touching layout or logic.

    python tableau/restyle.py              # rewrites tableau/disney_youtube_starter.twb (backup first)
    python tableau/restyle.py IN OUT       # or any copy

Why a script on the saved .twb, not make_starter_workbook.py: the workbook was polished by hand in
Tableau after the generator built it, and re-generating would lose that work.

The look matches the hosted "Ask the data" page (app/streamlit_app.py): cream page, white cards
with a thin ink outline, Georgia titles, a small coral Courier "kicker" over each page title, big
serif numbers, and a brighter blue / coral pair in the slots the old blue / orange held (same
meaning on every page: slot 1 = over 3 minutes / new releases / selected, slot 2 = up to 3 minutes / top 50).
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
    # 9. text fit: widen cut-off table columns, shorten long headers, tidy "Data as of"
    t = fit_text(t)
    t = label_bar_ends(t)
    # No Tablet layout: Tableau Public picks it on most laptops (screen height under ~800 px) and stretches
    # the page to the window, leaving gaps beside rows of fixed-width charts. Every screen gets the 1200x800 page.
    t = re.sub(r"\s*<devicelayouts>.*?</devicelayouts>", "", t, flags=re.S)
    # 10. colors (case-insensitive hex)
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



# ---- text fit (Dec 22: headers and row labels were cut off with "..") ----
# Header widths in px, per sheet: {field instance: width}. Cell width = the column width of measure tables.
HEADER_WIDTHS = {
    "P1 · Channel tiles": {"[federated.brand_daily].[none:brand:nk]": 205},
    "P2 · Release table": {"[federated.release].[none:published_date_utc:ok]": 92,
                           "[federated.release].[none:title:nk]": 150},
    "P3 · Title features": {"[federated.title].[none:feature:nk]": 150},
    "P5 · KPI tiles": {"[federated.build].[none:last_snapshot:ok]": 112,
                       "[federated.build].[none:refresh_or_remove_by:ok]": 140},
    "P5 · Validation checks": {"[federated.validation].[none:Calc_status_label:nk]": 56,
                               "[federated.validation].[none:check:nk]": 258},
    "P5 · Retention timeline": {"[federated.inventory].[none:snapshot_date:ok]": 100,
                                "[federated.inventory].[none:delete_on:ok]": 92},
    "P5 · Quota per run": {"[federated.runs].[none:run_ts_utc:ok]": 150,
                           "[federated.runs].[none:source:nk]": 58,
                           "[federated.runs].[none:mode:nk]": 82},
}
CELL_WIDTHS = {  # sheet: (column field or None, px)
    "P2 · Release table": ("[federated.release].[:Measure Names]", 76),
    "P5 · Validation checks": (None, 330),
    "P5 · Quota per run": ("[federated.runs].[:Measure Names]", 76),
}
CAPTIONS = {  # long field names that headers cut off
    "Published date utc": "Published",
    "Views at day 1": "Day 1",
    "Views at day 7": "Day 7",
    "Views (lifetime)": "Lifetime",
    "Quota units used": "Quota",
    "Day 1 views": "Day 1",       # names from the first text-fit round, so a re-run on that file also works
    "Day 7 views": "Day 7",
    "Lifetime views": "Lifetime",
    "Quota units": "Quota",
    "Videos returned": "Videos",
    "Error count": "Errors",
}
LEGEND_PX = 26  # one row; a taller legend did not wrap (it stayed one cut-off row), so the labels are shorter instead
SEGMENT_ALIASES = {  # page 4 legend labels (the footnote explains them)
    "New release (0-30 days)": "New (0-30 d)",
    "Other recent (31-365 days)": "Recent (≤1 yr)",
    "Untracked older catalog": "Untracked older",
}
DATE_AXIS_SHEETS = [  # rotated dates under these bars were cut off ("11/2.."): use a date axis like the Subscribers line
    "P1 · Daily views gained", "P1 · Videos added"]


def _sheet_span(t, name):
    i = t.find(f"<worksheet name='{name}'")
    return (i, t.index("</worksheet>", i)) if i >= 0 else (None, None)


def _add_format(seg, element, fmt):
    if fmt in seg:
        return seg
    rule = f"<style-rule element='{element}'>"
    if rule in seg:
        return seg.replace(rule, rule + "\n            " + fmt, 1)
    return seg.replace("<style>", f"<style>\n          {rule}\n            {fmt}\n          </style-rule>", 1)


BAR_LABEL_SHEETS = {"P2 · Day-7 views by video": "[federated.release].[sum:latest_views:qk]"}


def label_bar_ends(t):
    """View count at the end of each bar: one huge video sets the axis, so the rest are short bars."""
    for sheet, field in BAR_LABEL_SHEETS.items():
        i, j = _sheet_span(t, sheet)
        seg = t[i:j]
        if f"<text column='{field}' />" not in seg:
            seg = seg.replace("            <encodings>\n", f"            <encodings>\n              <text column='{field}' />\n", 1)
        if "mark-labels-show" not in seg:
            seg = seg.replace("              <style-rule element='pane'>",
                              "              <style-rule element='mark'>\n"
                              "                <format attr='mark-labels-show' value='true' />\n"
                              "                <format attr='mark-labels-cull' value='true' />\n"
                              "              </style-rule>\n"
                              "              <style-rule element='label'>\n"
                              "                <format attr='font-size' value='8' />\n"
                              "                <format attr='color' value='#6E6A63' />\n"
                              "              </style-rule>\n"
                              "              <style-rule element='pane'>", 1)
        t = t[:i] + seg + t[j:]
    return t


def fit_text(t):
    for old, new in CAPTIONS.items():
        t = t.replace(f"caption='{old}'", f"caption='{new}'")
    for sheet, widths in HEADER_WIDTHS.items():
        i, j = _sheet_span(t, sheet)
        if i is None:
            continue
        seg = t[i:j]
        seg = re.sub(r"\s*<format attr='width' field='[^']*' value='\d+' />", "", seg)
        for field, px in widths.items():
            seg = _add_format(seg, "header", f"<format attr='width' field='{field}' value='{px}' />")
        if sheet in CELL_WIDTHS:
            field, px = CELL_WIDTHS[sheet]
            seg = re.sub(r"\s*<format attr='width' value='\d+' />", "", seg)
            f = f" field='{field}'" if field else ""
            seg = _add_format(seg, "cell", f"<format attr='width'{f} value='{px}' />")
        t = t[:i] + seg + t[j:]
    # newest releases first: the oldest rows predate tracking, so their day-1/day-7 cells were blank
    i, j = _sheet_span(t, "P2 · Release table")
    seg = t[i:j]
    if "<natural-sort" not in seg:
        seg = seg.replace("</manual-sort>", "</manual-sort>\n          <natural-sort column='[federated.release].[none:published_date_utc:ok]' direction='DESC' />", 1)
    t = t[:i] + seg + t[j:]
    # "Data as of": label and date right-aligned and stacked, away from the channel filter
    t = re.sub(r"<run fontcolor='#6E6A63'( fontalignment='2')? fontsize='9'>Data as of \(UTC\)</run>",
               "<run fontalignment='2' fontcolor='#6E6A63' fontsize='9'>Data as of (UTC)</run>", t)
    i, j = _sheet_span(t, "Data as of")
    seg = t[i:j]
    for fmt in ("<format attr='text-align' value='right' />", "<format attr='vertical-align' value='top' />",
                "<format attr='font-size' value='11' />", "<format attr='color' value='#1B1B1F' />"):
        seg = _add_format(seg, "cell", fmt)
    t = t[:i] + seg + t[j:]
    # page 4 legend labels: aliases on the segment column (only in the data source definitions)
    k = t.find("<worksheets>")
    head = t[:k]
    for ds in ("federated.movers", "federated.split"):
        a = head.find(f"name='{ds}'")
        b = head.find("</datasource>", a)
        part = head[a:b]
        part = re.sub(r"(<column caption='Segment' datatype='string' name='\[segment\]' role='dimension' type='nominal')><aliases>.*?</aliases></column>",
                      r"\1 />", part, count=1)
        if True:
            al = "".join(f"<alias key='&quot;{k2}&quot;' value='{v}' />" for k2, v in SEGMENT_ALIASES.items())
            part = part.replace("<column caption='Segment' datatype='string' name='[segment]' role='dimension' type='nominal' />",
                                f"<column caption='Segment' datatype='string' name='[segment]' role='dimension' type='nominal'><aliases>{al}</aliases></column>", 1)
        head = head[:a] + part + head[b:]
    t = head + t[k:]
    for sheet in DATE_AXIS_SHEETS:
        i, j = _sheet_span(t, sheet)
        seg = re.sub(r"\s*<format attr='height' field='[^']*' value='\d+' />", "", t[i:j])
        seg = seg.replace("<column-instance column='[snapshot_date]' derivation='None' name='[none:snapshot_date:ok]' pivot='key' type='ordinal' />",
                          "<column-instance column='[snapshot_date]' derivation='None' name='[none:snapshot_date:qk]' pivot='key' type='quantitative' />")
        seg = seg.replace("[none:snapshot_date:ok]", "[none:snapshot_date:qk]")
        seg = _add_format(seg, "axis", "<format attr='title' class='0' field='[federated.brand_daily].[none:snapshot_date:qk]' scope='cols' value='' />")
        # bars on a date axis touch each other by default: a fixed, narrower size leaves a gap
        if "<format attr='size'" not in seg:
            seg = seg.replace("<format attr='mark-color' value='#2F6BFF' />",
                              "<format attr='mark-color' value='#2F6BFF' />\n                <format attr='size' value='0.6' />", 1)
        t = t[:i] + seg + t[j:]
    # page 4 legends: height = LEGEND_PX, chart above takes the difference
    for chart in ("P4 · Top movers", "P4 · Where views come from"):
        m = re.search(rf"<zone fixed-size='(\d+)' h='(\d+)'( id='\d+' is-fixed='true' leg-item-layout='horz' name='{re.escape(chart)}'[^>]*?) y='(\d+)' />", t)
        if not m or int(m.group(1)) == LEGEND_PX:
            continue
        dh = round((LEGEND_PX - int(m.group(1))) / 800 * 100000)
        t = t.replace(m.group(0), f"<zone fixed-size='{LEGEND_PX}' h='{int(m.group(2)) + dh}'{m.group(3)} y='{int(m.group(4)) - dh}' />")
        t = re.sub(rf"(<zone h=')(\d+)(' id='\d+' name='{re.escape(chart)}' w=)",
                   lambda k: f"{k.group(1)}{int(k.group(2)) - dh}{k.group(3)}", t, count=1)
    return t


if __name__ == "__main__":
    main()
