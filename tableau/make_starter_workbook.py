"""Generate a starter Tableau workbook (tableau/disney_youtube_starter.twb) wired to exports/.

    python tableau/make_starter_workbook.py

What it builds (a rough first draft to polish by hand, per docs/tableau_build_guide.md):
  * one data source per CSV in exports/, with field types, friendly names and roles
  * the Channel and Moving window parameters
  * the calculated fields from guide section 4 (Is selected channel, Avg views, ...)
  * the main sheets for all five pages, each filtered to the selected channel
  * five dashboards with a header (title, Channel selector, data date) and the
    source/disclaimer footer

Look: card layout (gray page, white cards), big-number tile rows, data-source color
maps, no axis titles (chart titles say it), selected channel highlighted on page 1.

Also: navigation buttons on every page, color legends, text (ATTR) in tooltips, and
"Watch on YouTube" menu links on the video bar charts (pages 2 and 4).

What it leaves for you (see the guide): relationships to dim_date/dim_channel, the
day-N pivot (Launch checkpoints), and fine layout tweaks.

Lessons from testing this generated XML in Tableau 2026.3 (keep them):
  * custom mark labels (<customized-label>) are ignored, so values go in tables
  * a plain dimension in a tooltip draws the sheet blank; use ATTR() (derivation "Attribute")
  * buttons and window simple-ids need format flags in <document-format-change-manifest>
  * the schema Tableau validates against is embedded in Contents/Resources/tablangres.rcc
    (strings ... | grep xs:) and the load-error dialog names the exact bad element
  * categorical color maps only apply when declared on the data source
  * flow-container children need is-fixed + fixed-size (pixels), or Tableau resizes them

Testing: DYI_OPEN_PAGE=N opens on page N; DYI_PAGE_SIZE=880x590 shrinks pages;
DYI_DEBUG_SHEETS="Sheet A|Sheet B" puts just those sheets on page 1.

The .twb holds no data, only connections to the CSVs, so it is safe to commit.
Never commit a .twbx or .hyper (they contain the API data; both are git-ignored).
Field types are read from data/warehouse.duckdb, so run warehouse/build.py first.
"""

import os
import uuid
from urllib.parse import quote
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
EXPORTS = ROOT / "exports"
DB = ROOT / "data" / "warehouse.duckdb"
OUT = ROOT / "tableau" / "disney_youtube_starter.twb"

USER_NS = "http://www.tableausoftware.com/xml/user"
ET.register_namespace("user", USER_NS)
U = "{%s}" % USER_NS

# Palette slots (docs/dashboard_ux_style_guide.md, section 3)
S1, S2, S3, S4, S5, S6, GRAY = "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#b4b4b4"
SEGMENT_COLORS = {"New release (0-30 days)": S1, "All-time top 50": S2,
                  "Other recent (31-365 days)": S3, "Untracked older catalog": GRAY}
FORMAT_COLORS = {"Long-form": S1, "Short": S2}
STATUS_COLORS = {"PASS": "#0aac23", "WARN": "#fbb315", "FAIL": "#dc3c3d"}
SOURCE_COLORS = {"cloud": S1, "local": S2}

# Sequential ramps (light -> dark) in each format's own hue, so color keeps meaning
# long-form = blue, Shorts = orange on every page
RAMP_BLUE = ["#dcebfb", "#8dbdf0", "#257de0", "#174f8f"]
RAMP_ORANGE = ["#fde6d5", "#f8ab7a", "#f47230", "#a8461a"]

# Color maps per data source: field -> {value: color}. Booleans are unquoted buckets.
DS_COLORS = {
    "brand_daily": {"Calc_is_selected": {True: S1, False: "#4d4d4d"}},
    "release": {"format": FORMAT_COLORS}, "format": {"format": FORMAT_COLORS},
    "title": {"format": FORMAT_COLORS}, "movers": {"segment": SEGMENT_COLORS},
    "split": {"segment": SEGMENT_COLORS}, "validation": {"status": STATUS_COLORS},
}

TYPE_MAP = {"VARCHAR": "string", "BIGINT": "integer", "INTEGER": "integer", "HUGEINT": "integer",
            "DOUBLE": "real", "FLOAT": "real", "DATE": "date", "TIMESTAMP": "datetime", "BOOLEAN": "boolean"}

# Numbers that are categories, not amounts (guide section 3.4)
NUMERIC_DIMENSIONS = {"publish_hour_pt", "publish_day_of_week_num_pt", "segment_order", "rank_day_7_in_channel",
                      "rank_last_day_in_channel", "rank_7d_in_channel", "ci_run_id", "lookback_days"}
STRING_IDS = {"ci_run_id"}

CAPTIONS = {  # friendly names (style guide, section 9); everything else gets sentence case
    "brand": "Channel", "last_snapshot": "Last snapshot", "refresh_or_remove_by": "Refresh or remove by",
    "snapshot_days": "Days of history", "run_ts_utc": "Run time (UTC)", "delete_on": "Delete on", "subscribers": "Subscribers (rounded)", "subscribers_gained": "Subscribers gained",
    "total_views": "Total views", "total_views_gained": "Views gained (channel)", "video_count": "Public videos",
    "videos_added": "Videos added (net)", "tracked_views_gained": "Views gained (tracked videos)",
    "views_gained_last_day": "Views gained (last day)", "views_gained_7d": "Views gained (last 7 days)",
    "avg_daily_views_7d": "Avg daily views (last 7 days)", "latest_views": "Views (lifetime)",
    "views_day_7": "Views at day 7", "views_day_1": "Views at day 1", "views_day_3": "Views at day 3",
    "views_day_14": "Views at day 14", "views_day_28": "Views at day 28",
    "publish_hour_pt": "Hour published (PT)", "publish_day_of_week_pt": "Day published (PT)",
    "quota_units_est": "Quota units used", "n_videos": "Videos (n)", "check": "Check",
}

DATASOURCES = [  # (internal name, caption, csv/table)
    ("brand_daily", "Brand daily", "mart_brand_daily"),
    ("channels", "Channels", "dim_channel"),
    ("release", "Release performance", "mart_video_first_n_days"),
    ("format", "Format performance", "mart_format_performance"),
    ("title", "Title features", "mart_title_features"),
    ("timing", "Publish timing", "mart_publish_timing"),
    ("movers", "Video movers", "mart_video_movers"),
    ("split", "Channel views split", "mart_channel_views_split"),
    ("build", "Build", "meta_build"),
    ("validation", "Validation", "meta_validation"),
    ("inventory", "Snapshot inventory", "meta_snapshot_inventory"),
    ("runs", "Pipeline runs", "meta_runs"),
]

P_CHANNEL = "[Parameters].[Parameter 1]"
P_WINDOW = "[Parameters].[Parameter 2]"

# Calculated fields per data source: (id, caption, datatype, role, type, formula)
SEL = ("Calc_is_selected", "Is selected channel", "boolean", "dimension", "nominal", f"[brand] = {P_CHANNEL}")
AVG_VIEWS = ("Calc_avg_views", "Avg views", "real", "measure", "quantitative", "SUM([sum_views]) / SUM([n_videos])")
AVG_D7 = ("Calc_avg_d7", "Avg views at day 7", "real", "measure", "quantitative",
          "SUM([sum_views_day_7]) / SUM([n_with_day_7])")
LINK = ("Calc_link", "Video link", "string", "dimension", "nominal", '"https://www.youtube.com/watch?v=" + [video_id]')
CALCS = {
    "brand_daily": [SEL, ("Calc_latest", "Is latest snapshot", "boolean", "dimension", "nominal",
                          "[snapshot_date] = {FIXED : MAX([snapshot_date])}")],
    "release": [SEL, LINK, ("Calc_has_d7", "Has day-7 value", "boolean", "dimension", "nominal", "NOT ISNULL([views_day_7])")],
    "format": [SEL, AVG_VIEWS, AVG_D7],
    "title": [SEL, AVG_VIEWS, AVG_D7],
    "timing": [SEL, AVG_VIEWS, AVG_D7,
               ("Calc_enough", "Enough videos", "boolean", "measure", "nominal", "SUM([n_videos]) >= 3")],
    "movers": [SEL, LINK,
               ("Calc_win_views", "Views gained (window)", "integer", "measure", "quantitative",
                f'IF {P_WINDOW} = "Last day" THEN [views_gained_last_day] ELSE [views_gained_7d] END'),
               ("Calc_win_rank", "Rank in channel (window)", "integer", "dimension", "ordinal",
                f'IF {P_WINDOW} = "Last day" THEN [rank_last_day_in_channel] ELSE [rank_7d_in_channel] END'),
               ("Calc_top15", "Is top 15", "boolean", "dimension", "nominal",
                f'(IF {P_WINDOW} = "Last day" THEN [rank_last_day_in_channel] ELSE [rank_7d_in_channel] END) <= 15')],
    "split": [SEL],
    "build": [("Calc_days_left", "Days until refresh deadline", "integer", "measure", "quantitative",
               "DATEDIFF('day', TODAY(), [refresh_or_remove_by])")],
    "validation": [("Calc_status_label", "Status label", "string", "dimension", "nominal",
                    'CASE [status] WHEN "PASS" THEN "✓ Pass" WHEN "WARN" THEN "! Warn" WHEN "FAIL" THEN "✕ Fail" END')],
    "inventory": [("Calc_days_stored", "Days kept", "integer", "measure", "quantitative",
                   "DATEDIFF('day', [snapshot_date], [delete_on])")],
}


FMT_MILLIONS = "n#,##0,,.0M;-#,##0,,.0M"   # 13.9M: channel-level totals
FMT_NUMBER = "n#,##0;-#,##0"              # 1,234,567: everything else (full numbers)
MILLIONS = {"subscribers", "total_views"}


def number_format(name, dtype, role):
    if role != "measure" or dtype not in ("integer", "real"):
        return {}
    return {"default-format": FMT_MILLIONS if name in MILLIONS else FMT_NUMBER}


# Chart titles and captions (style guide: every number says what it counts; caveats sit
# next to the chart). Shown as the sheet title on the dashboards.
TITLES = {
    "Data as of": ("Data as of (UTC)", None),
    "P1 · Channel tiles": ("All channels", "Alphabetical, no totals or rankings. Selected channel in blue."),
    "P1 · Subscribers trend": ("Subscribers", "YouTube rounds public subscriber counts to 3 significant figures, so the line moves in steps."),
    "P1 · Daily views gained": ("Views gained per day (whole channel)", "Needs 2+ snapshot days."),
    "P1 · Videos added": ("Videos added per day (net)", "Uploads minus removed or private videos."),
    "P2 · Day-7 views by video": ("Recent releases: views so far", "Within this channel. Right-click a bar: Watch on YouTube."),
    "P2 · Release table": ("Release checkpoints", "Views at day 1 · day 7 · today."),
    "P3 · Shorts vs long-form": ("Average views: Shorts vs. long-form", "Videos published 7-365 days ago. Label = number of videos."),
    "P3 · Publish day × hour (long-form)": ("Long-form: average views by publish day and hour (PT)", "Darker = more views. Cells with fewer than 3 videos are hidden."),
    "P3 · Publish day × hour (Shorts)": ("Shorts: average views by publish day and hour (PT)", "Own color scale: Shorts and long-form views differ a lot."),
    "P3 · Title features": ("Average views by title feature", "Associations, not causes."),
    "P4 · KPI: views gained": ("Views gained since the last snapshot", None),
    "P4 · Top movers": ("Top 15 videos gaining views now", "Color = why the video is tracked. Right-click a bar: Watch on YouTube."),
    "P4 · Where views come from": ("Where the channel's daily views come from", "Absolute views, not shares. Needs 2+ snapshot days."),
    "P5 · KPI tiles": ("Pipeline status", None),
    "P5 · Validation checks": ("Validation checks (latest build)", None),
    "P5 · Retention timeline": ("Stored snapshot days", "Each day is deleted 30 days after it was taken."),
    "P5 · Quota per run": ("API quota units per run", "Daily limit: 10,000 units."),
}


# A line break inside formatted text, as Tableau writes it ("Æ" + newline, saved as Æ&#10;)
NEWLINE = "Æ\n"


def caption(col):
    return CAPTIONS.get(col, col.replace("_", " ").capitalize())


def ds_id(key):
    return f"federated.{key}"


def load_schema():
    con = duckdb.connect(str(DB), read_only=True)
    schema = {}
    for key, _, table in DATASOURCES:
        cols = []
        for name, dtype, *_ in con.execute(f"DESCRIBE {table}").fetchall():
            t = TYPE_MAP.get(dtype.split("(")[0], "string")
            if name in STRING_IDS:
                t = "string"
            cols.append((name, t))
        schema[key] = cols
    con.close()
    return schema


def field_role(name, dtype):
    if dtype in ("string", "boolean"):
        return "dimension", "nominal"
    if dtype in ("date", "datetime"):
        return "dimension", "ordinal"
    if name in NUMERIC_DIMENSIONS:
        return "dimension", "ordinal"
    return "measure", "quantitative"


def build_datasources(root, schema, brands):
    dss = ET.SubElement(root, "datasources")

    # Parameters
    p = ET.SubElement(dss, "datasource", hasconnection="false", inline="true", name="Parameters", version="18.1")
    ET.SubElement(p, "aliases", enabled="yes")
    for pid, cap, values, default in [("Parameter 1", "Channel", brands, "Disney"),
                                      ("Parameter 2", "Moving window", ["Last day", "Last 7 days"], "Last day")]:
        c = ET.SubElement(p, "column", caption=cap, datatype="string", name=f"[{pid}]",
                          **{"param-domain-type": "list"}, role="measure", type="nominal", value=f'"{default}"')
        ET.SubElement(c, "calculation", {"class": "tableau", "formula": f'"{default}"'})
        members = ET.SubElement(c, "members")
        for v in values:
            ET.SubElement(members, "member", value=f'"{v}"')

    for key, cap, table in DATASOURCES:
        d = ET.SubElement(dss, "datasource", caption=cap, inline="true", name=ds_id(key), version="18.1")
        conn = ET.SubElement(d, "connection", {"class": "federated"})
        ncs = ET.SubElement(conn, "named-connections")
        nc = ET.SubElement(ncs, "named-connection", caption=table, name=f"textscan.{key}")
        ET.SubElement(nc, "connection", {"class": "textscan", "directory": str(EXPORTS),
                                         "filename": f"{table}.csv", "password": "", "server": ""})
        rel = ET.SubElement(conn, "relation", connection=f"textscan.{key}", name=f"{table}.csv",
                            table=f"[{table}#csv]", type="table")
        cols_el = ET.SubElement(rel, "columns", {"character-set": "UTF-8", "header": "yes",
                                                 "locale": "en_US", "separator": ","})
        for i, (name, dtype) in enumerate(schema[key]):
            ET.SubElement(cols_el, "column", datatype=dtype, name=name, ordinal=str(i))
        ET.SubElement(d, "aliases", enabled="yes")
        for name, dtype in schema[key]:
            role, typ = field_role(name, dtype)
            ET.SubElement(d, "column", caption=caption(name), datatype=dtype, **number_format(name, dtype, role),
                          name=f"[{name}]", role=role, type=typ)
        for cid, ccap, dtype, role, typ, formula in CALCS.get(key, []):
            c = ET.SubElement(d, "column", caption=ccap, datatype=dtype, **number_format(cid, dtype, role),
                              name=f"[{cid}]", role=role, type=typ)
            ET.SubElement(c, "calculation", {"class": "tableau", "formula": formula})
        if key in DS_COLORS:
            for field in DS_COLORS[key]:
                ET.SubElement(d, "column-instance", column=f"[{field}]", derivation="None",
                              name=f"[none:{field}:nk]", pivot="key", type="nominal")
            rule = ET.SubElement(ET.SubElement(d, "style"), "style-rule", element="mark")
            for field, cmap in DS_COLORS[key].items():
                enc = ET.SubElement(rule, "encoding", attr="color", field=f"[none:{field}:nk]", type="palette")
                for value, hexv in cmap.items():
                    b = ET.SubElement(ET.SubElement(enc, "map", to=hexv), "bucket")
                    b.text = str(value).lower() if isinstance(value, bool) else f'"{value}"'


# ---------------------------------------------------------------- worksheets

DERIV = {"none": "None", "sum": "Sum", "min": "Min", "max": "Max", "usr": "User", "avg": "Avg",
         "attr": "Attribute"}
TYPES = {"nk": "nominal", "ok": "ordinal", "qk": "quantitative"}


def inst(field, deriv="none", typ="nk"):
    return (field, deriv, typ)


def inst_name(i):
    return f"[{i[1]}:{i[0]}:{i[2]}]"


def ref(key, i):
    return f"[{ds_id(key)}].{inst_name(i)}"


def worksheet(parent, name, key, schema, mark, rows=(), cols=(), filters=(), color=None, text=(), size=None,
              detail=(), sort=None, color_palette=None, tooltip=(), hide_field_labels=False,
              measure_values=(), ban=False):
    """ban=True: a 'big number' tile row (large bold values, small gray labels)."""
    # Tooltips take measures or ATTR() text: a plain dimension in a tooltip draws the sheet blank.
    tooltip = [t for t in tooltip if t[2] == "qk" or t[1] == "attr"]
    ws = ET.SubElement(parent, "worksheet", name=name)
    if name in TITLES:
        head, sub = TITLES[name]
        ft = ET.SubElement(ET.SubElement(ET.SubElement(ws, "layout-options"), "title"), "formatted-text")
        ET.SubElement(ft, "run", bold="true", fontcolor="#191919", fontsize="13").text = head
        if sub:
            ET.SubElement(ft, "run").text = NEWLINE
            ET.SubElement(ft, "run", fontcolor="#6b6b6b", fontsize="10").text = sub
    table = ET.SubElement(ws, "table")
    view = ET.SubElement(table, "view")
    dsl = ET.SubElement(view, "datasources")
    uses_params = key in CALCS and any("[Parameters]" in c[5] for c in CALCS[key])
    # The FIRST data source listed is the sheet's primary source, so the real data goes
    # first and Parameters (which has no connection) second, as in Tableau's own files.
    ET.SubElement(dsl, "datasource", caption=dict((k, c) for k, c, _ in DATASOURCES)[key], name=ds_id(key))
    if uses_params:
        ET.SubElement(dsl, "datasource", name="Parameters")

    if uses_params:
        pdeps = ET.SubElement(view, "datasource-dependencies", datasource="Parameters")
        for pid, cap, default in [("Parameter 1", "Channel", "Disney"), ("Parameter 2", "Moving window", "Last day")]:
            c = ET.SubElement(pdeps, "column", caption=cap, datatype="string", name=f"[{pid}]",
                              **{"param-domain-type": "list"}, role="measure", type="nominal", value=f'"{default}"')
            ET.SubElement(c, "calculation", {"class": "tableau", "formula": f'"{default}"'})

    used = [i for i in [*rows, *cols, *measure_values, *[f[0] for f in filters], color, *text, size, *detail, *tooltip,
                        *(sort[2:3] if sort else [])] if i]
    deps = ET.SubElement(view, "datasource-dependencies", datasource=ds_id(key))
    for name, dtype in schema[key]:
        role, typ = field_role(name, dtype)
        ET.SubElement(deps, "column", caption=caption(name), datatype=dtype, **number_format(name, dtype, role),
                      name=f"[{name}]", role=role, type=typ)
    for cid, ccap, dtype, role, typ, formula in CALCS.get(key, []):
        c = ET.SubElement(deps, "column", caption=ccap, datatype=dtype, **number_format(cid, dtype, role),
                          name=f"[{cid}]", role=role, type=typ)
        ET.SubElement(c, "calculation", {"class": "tableau", "formula": formula})
    seen = set()
    for i in used:
        if inst_name(i) in seen:
            continue
        seen.add(inst_name(i))
        ET.SubElement(deps, "column-instance", column=f"[{i[0]}]", derivation=DERIV[i[1]],
                      name=inst_name(i), pivot="key", type=TYPES[i[2]])

    for f, member in filters:
        fl = ET.SubElement(view, "filter", {"class": "categorical", "column": ref(key, f)})
        ET.SubElement(fl, "groupfilter", {"function": "member", "level": inst_name(f), "member": member,
                                          U + "ui-domain": "database", U + "ui-enumeration": "inclusive",
                                          U + "ui-marker": "enumerate"})
    if measure_values:
        # A plain table of several measures: Measure Names across, Measure Values in the cells
        mf = ET.SubElement(view, "filter", {"class": "categorical", "column": f"[{ds_id(key)}].[:Measure Names]"})
        un = ET.SubElement(mf, "groupfilter", {"function": "union", U + "op": "manual"})
        for m in measure_values:
            ET.SubElement(un, "groupfilter", {"function": "member", "level": "[:Measure Names]",
                                              "member": f'"{ref(key, m)}"'})
        ms = ET.SubElement(view, "sort", {"class": "manual", "column": f"[{ds_id(key)}].[:Measure Names]", "direction": "ASC"})
        dic = ET.SubElement(ms, "dictionary")
        for m in measure_values:
            ET.SubElement(dic, "bucket").text = f'"{ref(key, m)}"'
    if sort:
        # Plain <sort class="computed">: <computed-sort> needs the SortTagCleanup format flag.
        ET.SubElement(view, "sort", {"class": "computed", "column": ref(key, sort[0]),
                                     "direction": sort[1], "using": ref(key, sort[2])})
    if filters:
        slices = ET.SubElement(view, "slices")
        for f, _ in filters:
            ET.SubElement(slices, "column").text = ref(key, f)
    ET.SubElement(view, "aggregation", value="true")

    style = ET.SubElement(table, "style")
    if mark != "Text":
        # Chart titles already say what the axes measure: drop the axis titles
        ax = ET.SubElement(style, "style-rule", element="axis")
        for scope, fields in (("rows", rows), ("cols", cols)):
            for f in fields:
                if f[2] == "qk":
                    ET.SubElement(ax, "format", {"attr": "title", "class": "0", "field": ref(key, f),
                                                 "scope": scope, "value": ""})
        hide_field_labels = True
    if ban:
        cell = ET.SubElement(style, "style-rule", element="cell")
        ET.SubElement(cell, "format", attr="font-size", value="20")
        ET.SubElement(cell, "format", attr="font-weight", value="bold")
        ET.SubElement(cell, "format", attr="color", value="#191919")
        ET.SubElement(cell, "format", attr="text-align", value="center")
        hdr = ET.SubElement(style, "style-rule", element="header")
        ET.SubElement(hdr, "format", attr="font-size", value="9")
        ET.SubElement(hdr, "format", attr="color", value="#6b6b6b")
        ET.SubElement(hdr, "format", attr="text-align", value="center")
    tbl = ET.SubElement(style, "style-rule", element="table")
    ET.SubElement(tbl, "format", attr="show-null-value-warning", value="false")
    if hide_field_labels:
        wsr = ET.SubElement(style, "style-rule", element="worksheet")
        ET.SubElement(wsr, "format", attr="display-field-labels", scope="cols", value="false")
        ET.SubElement(wsr, "format", attr="display-field-labels", scope="rows", value="false")
    grid = ET.SubElement(style, "style-rule", element="gridline")   # style guide 7: no vertical gridlines
    ET.SubElement(grid, "format", attr="line-visibility", scope="cols", value="off")
    if mark == "Text":
        ET.SubElement(grid, "format", attr="line-visibility", scope="rows", value="off")
    if color is not None and color_palette:   # categorical colors live on the data source (DS_COLORS)
        # A list of hex colors = a light-to-dark ramp stored in the workbook itself
        rule = ET.SubElement(style, "style-rule", element="mark")
        enc = ET.SubElement(rule, "encoding", attr="color", field=ref(key, color), type="custom-interpolated")
        cp = ET.SubElement(enc, "color-palette", custom="true", name="", type="ordered-sequential")
        for hexv in color_palette:
            ET.SubElement(cp, "color").text = hexv

    panes = ET.SubElement(table, "panes")
    pane = ET.SubElement(panes, "pane", {"selection-relaxation-option": "selection-relaxation-allow"})
    pv = ET.SubElement(pane, "view")
    ET.SubElement(pv, "breakdown", value="auto")
    ET.SubElement(pane, "mark", {"class": mark})
    if measure_values:
        enc = ET.SubElement(pane, "encodings")
        if color:
            ET.SubElement(enc, "color", column=ref(key, color))
        ET.SubElement(enc, "text", column=f"[{ds_id(key)}].[Multiple Values]")
    elif color or text or size or detail or tooltip:
        enc = ET.SubElement(pane, "encodings")
        if color:
            ET.SubElement(enc, "color", column=ref(key, color))
        if size:
            ET.SubElement(enc, "size", column=ref(key, size))
        for t in text:
            ET.SubElement(enc, "text", column=ref(key, t))
        for d in detail:
            ET.SubElement(enc, "lod", column=ref(key, d))
        for t in tooltip:
            ET.SubElement(enc, "tooltip", column=ref(key, t))
    if color is None and mark in ("Bar", "Line", "Square"):
        # Single-series charts use palette slot 1 (style guide 3.1)
        ps = ET.SubElement(ET.SubElement(pane, "style"), "style-rule", element="mark")
        ET.SubElement(ps, "format", attr="mark-color", value=S1)
    ET.SubElement(table, "rows").text = " / ".join(ref(key, r) for r in rows) if rows else None
    ET.SubElement(table, "cols").text = (f"[{ds_id(key)}].[:Measure Names]" if measure_values else
                                         " / ".join(ref(key, c) for c in cols) if cols else None)
    return name


def build_worksheets(root, schema):
    wss = ET.SubElement(root, "worksheets")
    W = lambda *a, **k: worksheet(wss, *a, schema=schema, **k)  # noqa: E731
    sel = inst("Calc_is_selected")
    selected = [(sel, "true")]

    # Shared header sheet
    W("Data as of", "build", mark="Text", text=[inst("last_snapshot", "none", "ok")])

    # Page 1: one row per channel, alphabetical (no totals, no ranking)
    tiles = [inst("subscribers", "sum", "qk"), inst("total_views", "sum", "qk"),
             inst("video_count", "sum", "qk"), inst("total_views_gained", "sum", "qk")]
    W("P1 · KPI", "brand_daily", mark="Text", ban=True,
      filters=selected + [(inst("Calc_latest"), "true")],
      measure_values=tiles + [inst("videos_added", "sum", "qk")])
    W("P1 · Channel tiles", "brand_daily", mark="Text", rows=[inst("brand")], color=sel,
      filters=[(inst("Calc_latest"), "true")], measure_values=tiles)
    W("P1 · Subscribers trend", "brand_daily", mark="Line", filters=selected,
      cols=[inst("snapshot_date", "none", "qk")], rows=[inst("subscribers", "sum", "qk")])
    W("P1 · Daily views gained", "brand_daily", mark="Bar", filters=selected,
      cols=[inst("snapshot_date", "none", "ok")], rows=[inst("total_views_gained", "sum", "qk")],
      tooltip=[inst("days_since_prev_snapshot", "min", "qk")])
    W("P1 · Videos added", "brand_daily", mark="Bar", filters=selected,
      cols=[inst("snapshot_date", "none", "ok")], rows=[inst("videos_added", "sum", "qk")])

    # Page 2
    W("P2 · Day-7 views by video", "release", mark="Bar", filters=selected,
      rows=[inst("title")], cols=[inst("latest_views", "sum", "qk")],
      sort=(inst("title"), "DESC", inst("latest_views", "sum", "qk")),
      color=inst("format"),
      detail=[inst("video_id")],
      tooltip=[inst("content_type", "attr", "nk"), inst("published_date_utc", "attr", "ok"),
               inst("views_day_1", "sum", "qk"), inst("views_day_7", "sum", "qk")])
    W("P2 · Release table", "release", mark="Text", filters=selected,
      rows=[inst("published_date_utc", "none", "ok"), inst("title")],
      measure_values=[inst("views_day_1", "sum", "qk"), inst("views_day_7", "sum", "qk"),
                      inst("latest_views", "sum", "qk")])

    # Page 3
    W("P3 · Shorts vs long-form", "format", mark="Bar", filters=selected,
      rows=[inst("format")], cols=[inst("Calc_avg_views", "usr", "qk")],
      color=inst("format"), text=[inst("n_videos", "sum", "qk")],
      tooltip=[inst("Calc_avg_d7", "usr", "qk"), inst("n_with_day_7", "sum", "qk")])
    for fmt, label, ramp in (("Long-form", "long-form", RAMP_BLUE), ("Short", "Shorts", RAMP_ORANGE)):
        W(f"P3 · Publish day × hour ({label})", "timing", mark="Square",
          filters=selected + [(inst("format"), f'"{fmt}"'), (inst("Calc_enough", "usr", "nk"), "true")],
          rows=[inst("publish_day_of_week_pt")], cols=[inst("publish_hour_pt", "none", "ok")],
          sort=(inst("publish_day_of_week_pt"), "ASC", inst("publish_day_of_week_num_pt", "min", "qk")),
          color=inst("Calc_avg_views", "usr", "qk"), color_palette=ramp,
          tooltip=[inst("n_videos", "sum", "qk")])
    W("P3 · Title features", "title", mark="Bar", filters=selected,
      rows=[inst("feature"), inst("feature_value")], cols=[inst("format"), inst("Calc_avg_views", "usr", "qk")],
      color=inst("format"), tooltip=[inst("n_videos", "sum", "qk")])

    # Page 4
    W("P4 · KPI: views gained", "brand_daily", mark="Text", ban=True,
      filters=selected + [(inst("Calc_latest"), "true")],
      measure_values=[inst("total_views_gained", "sum", "qk"), inst("tracked_views_gained", "sum", "qk")])
    W("P4 · Top movers", "movers", mark="Bar", filters=selected + [(inst("Calc_top15"), "true")],
      rows=[inst("title")], cols=[inst("Calc_win_views", "sum", "qk")],
      sort=(inst("title"), "ASC", inst("Calc_win_rank", "min", "qk")),
      color=inst("segment"), detail=[inst("video_id")],
      tooltip=[inst("latest_views", "sum", "qk"), inst("days_since_publish", "min", "qk"),
               inst("avg_daily_views_7d", "sum", "qk"), inst("days_covered_7d", "min", "qk")])
    W("P4 · Where views come from", "split", mark="Bar", filters=selected,
      cols=[inst("snapshot_date", "none", "ok")], rows=[inst("views_gained", "sum", "qk")],
      color=inst("segment"),
      tooltip=[inst("n_videos", "sum", "qk"), inst("days_since_prev_snapshot", "min", "qk")])

    # Page 5
    W("P5 · KPI tiles", "build", mark="Text", ban=True,
      rows=[inst("last_snapshot", "none", "ok"), inst("refresh_or_remove_by", "none", "ok")],
      measure_values=[inst("snapshot_days", "sum", "qk"), inst("Calc_days_left", "sum", "qk")])
    W("P5 · Validation checks", "validation", mark="Text",
      rows=[inst("Calc_status_label"), inst("check")], text=[inst("detail")], hide_field_labels=True,
      color=inst("status"))
    W("P5 · Retention timeline", "inventory", mark="Text",
      rows=[inst("snapshot_date", "none", "ok"), inst("delete_on", "none", "ok")],
      measure_values=[inst("videos", "sum", "qk"), inst("Calc_days_stored", "sum", "qk")])
    W("P5 · Quota per run", "runs", mark="Text",
      rows=[inst("run_ts_utc", "none", "ok"), inst("source"), inst("mode")],
      measure_values=[inst("quota_units_est", "sum", "qk"), inst("videos_returned", "sum", "qk"),
                      inst("error_count", "sum", "qk")])

# ---------------------------------------------------------------- dashboards

FOOTER = ("Source: YouTube Data API · Independent portfolio project, not affiliated with, sponsored by, "
          "or endorsed by The Walt Disney Company or any of its brands. · Built with Claude Code")

# Each page: (name, show Channel selector, note under the charts, body rows).
# A body row = (relative height, [(relative width, [(sheet, relative height), ...]), ...]):
# columns side by side, and sheets stacked inside a column.
PAGES = [
    ("1. Portfolio overview", True, None, [
        (13, [(100, [("P1 · KPI", 1)])]),
        (50, [(100, [("P1 · Channel tiles", 1)])]),
        (36, [(34, [("P1 · Subscribers trend", 1)]), (33, [("P1 · Daily views gained", 1)]),
              (33, [("P1 · Videos added", 1)])])]),
    ("2. Release performance", True, "Day N = first daily snapshot at least N days after publish. Videos "
     "published before tracking began (Nov 25, 2026) only have later checkpoints.", [
        (100, [(60, [("P2 · Day-7 views by video", 1)]), (40, [("P2 · Release table", 1)])])]),
    ("3. Format & timing", True, "Compares videos published 7-365 days ago. Associations, not causes. "
     "Day-x-hour cells with fewer than 3 videos are hidden.", [
        (100, [(40, [("P3 · Shorts vs long-form", 3), ("P3 · Title features", 5)]),
               (60, [("P3 · Publish day × hour (long-form)", 1), ("P3 · Publish day × hour (Shorts)", 1)])])]),
    ("4. What's moving now", True, "'Untracked older catalog' = channel views gained minus the videos this "
     "project tracks. Channel and video totals update at slightly different times: read it across several days.", [
        (19, [(100, [("P4 · KPI: views gained", 1)])]),
        (82, [(55, [("P4 · Top movers", 1)]), (45, [("P4 · Where views come from", 1)])])]),
    ("5. Data health", False, "Pipeline metadata, not YouTube statistics. Each snapshot day is deleted 30 "
     "days after it was taken (YouTube API policy).", [
        (19, [(100, [("P5 · KPI tiles", 1)])]),
        (82, [(55, [("P5 · Validation checks", 1)]),
              (45, [("P5 · Retention timeline", 1), ("P5 · Quota per run", 1)])])]),
]

PAGE_W, PAGE_H = os.environ.get("DYI_PAGE_SIZE", "1200x800").split("x")   # smaller only for screenshots
if os.environ.get("DYI_DEBUG_SHEETS"):   # testing only: show these sheets alone on page 1
    PAGES[0] = ("1. Debug", False, None, [(1, [(100, [(n, 1)])]) for n in os.environ["DYI_DEBUG_SHEETS"].split("|")])
HEADER_H, NAV_H, NOTE_H, FOOTER_H = 8.5, 4.5, 4.0, 4.0   # percent of the 800 px page height


def build_dashboards(root):
    """Tiled layout as Tableau writes it: a vertical flow of rows, each row a horizontal
    flow of columns, each column a vertical flow of sheets. Every child's x/y/w/h (in
    Tableau's 100,000-unit grid) exactly fills its parent's box."""
    dbs = ET.SubElement(root, "dashboards")
    zid = iter(range(1, 10_000))
    U_ = lambda v: str(round(v * 1000))  # percent -> grid units  # noqa: E731

    def zone(parent, x, y, w, h, **attrs):
        a = {"h": U_(h), "id": str(next(zid)), "w": U_(w), "x": U_(x), "y": U_(y)}
        a.update({k.replace("_", "-"): v for k, v in attrs.items()})
        return ET.SubElement(parent, "zone", a)

    pw, ph = int(PAGE_W), int(PAGE_H)

    def fixed(attrs, px):
        """Pin a zone's size in pixels along its parent's flow (Tableau shares out only
        the space left after fixed zones, so every zone but the last in a flow is pinned)."""
        attrs.update(is_fixed="true", fixed_size=str(round(px)))
        return attrs

    def text(parent, txt, x, y, w, h, size, bold=False, color="#191919", **attrs):
        z = zone(parent, x, y, w, h, type_v2="text", **attrs)
        run = ET.SubElement(ET.SubElement(z, "formatted-text"), "run", fontcolor=color, fontsize=str(size))
        if bold:
            run.set("bold", "true")
        run.text = txt

    for name, has_channel, note, rows in PAGES:
        d = ET.SubElement(dbs, "dashboard", name=name)
        ET.SubElement(d, "style")
        ET.SubElement(d, "size", maxheight=PAGE_H, maxwidth=PAGE_W, minheight=PAGE_H, minwidth=PAGE_W,
                      **{"sizing-mode": "fixed"})
        dsl = ET.SubElement(d, "datasources")
        ET.SubElement(dsl, "datasource", name="Parameters")
        deps = ET.SubElement(d, "datasource-dependencies", datasource="Parameters")
        for pid, cap, default in [("Parameter 1", "Channel", "Disney"), ("Parameter 2", "Moving window", "Last day")]:
            c = ET.SubElement(deps, "column", caption=cap, datatype="string", name=f"[{pid}]",
                              **{"param-domain-type": "list"}, role="measure", type="nominal", value=f'"{default}"')
            ET.SubElement(c, "calculation", {"class": "tableau", "formula": f'"{default}"'})
        zones = ET.SubElement(d, "zones")
        base = zone(zones, 0, 0, 100, 100, type_v2="layout-basic")
        page = zone(base, 0, 0, 100, 100, type_v2="layout-flow", param="vert")

        # Header: title | Channel | (Moving window) | Data as of
        header = zone(page, 0, 0, 100, HEADER_H, type_v2="layout-flow", param="horz",
                      **fixed({}, ph * HEADER_H / 100))
        items = [("title", 46)]
        if has_channel:
            items.append(("channel", 18))
        if name.startswith("4."):
            items.append(("window", 14))
        items.append(("asof", 22))
        scale = 100 / sum(w for _, w in items)
        x = 0.0
        for i, (kind, w) in enumerate(items):
            w *= scale
            pin = fixed({}, pw * w / 100) if i < len(items) - 1 else {}
            if kind == "title":
                text(header, name.split(". ", 1)[1], x, 0, w, HEADER_H, 18, bold=True, **pin)
            elif kind == "channel":
                zone(header, x, 0, w, HEADER_H, type_v2="paramctrl", param=P_CHANNEL, mode="compact", **pin)
            elif kind == "window":
                zone(header, x, 0, w, HEADER_H, type_v2="paramctrl", param=P_WINDOW, mode="compact", **pin)
            else:
                box = zone(header, x, 0, w, HEADER_H, type_v2="layout-flow", param="vert", **pin)
                text(box, "Data as of (UTC)", x, 0, w, HEADER_H * 0.4, 9, color="#666666",
                     **fixed({}, ph * HEADER_H * 0.4 / 100))
                zone(box, x, HEADER_H * 0.4, w, HEADER_H * 0.6, name="Data as of", show_title="false")
            x += w

        # Navigation: one text button per page (Tableau "Navigation" objects)
        nav = zone(page, 0, HEADER_H, 100, NAV_H, type_v2="layout-flow", param="horz",
                   **fixed({}, ph * NAV_H / 100))
        bw = 100 / (len(PAGES) + 1)
        for i, (target, *_rest) in enumerate(PAGES):
            b = zone(nav, i * bw, HEADER_H, bw, NAV_H, type_v2="dashboard-object", **fixed({}, pw * 0.13))
            btn = ET.SubElement(b, "button", {"action": f'tabdoc:goto-sheet window-id="{window_id(target)}"',
                                              "button-type": "text"})
            vs = ET.SubElement(btn, "button-visual-state")
            label = NAV_LABELS[i] if i < len(NAV_LABELS) else target
            ET.SubElement(vs, "caption").text = ("● " if target == name else "") + label
        zone(nav, len(PAGES) * bw, HEADER_H, bw, NAV_H, type_v2="empty")

        cards = []

        def place(parent, x, y, w, h, sheet, pin):
            """A sheet on a white card, with its color legend underneath when it has one."""
            title = {"show_title": "false"} if sheet in NO_TITLE else {}
            if sheet not in LEGENDS:
                cards.append(zone(parent, x, y, w, h, name=sheet, **pin, **title))
                return
            box = zone(parent, x, y, w, h, type_v2="layout-flow", param="vert", **pin)
            cards.append(box)
            lh = LEGEND_PX / ph * 100
            zone(box, x, y, w, h - lh, name=sheet, **title)
            key, field = LEGENDS[sheet]
            zone(box, x, y + h - lh, w, lh, name=sheet, pane_specification_id="0",
                 param=f"[{ds_id(key)}].[none:{field}:nk]", leg_item_layout="horz", show_title="false",
                 type_v2="color", **fixed({}, LEGEND_PX))

        # Body rows
        body_h = 100 - HEADER_H - NAV_H - (NOTE_H if note else 0) - FOOTER_H
        total = sum(h for h, _ in rows)
        y = HEADER_H + NAV_H
        for ri, (rh, cols) in enumerate(rows):
            rh = body_h * rh / total
            row = zone(page, 0, y, 100, rh, type_v2="layout-flow", param="horz",
                       **fixed({}, ph * rh / 100))
            cx = 0.0
            for ci, (cw, sheets) in enumerate(cols):
                pin = fixed({}, pw * cw / 100)
                if len(sheets) == 1:
                    place(row, cx, y, cw, rh, sheets[0][0], pin)
                else:
                    col = zone(row, cx, y, cw, rh, type_v2="layout-flow", param="vert", **pin)
                    sy, share = y, sum(sh for _, sh in sheets)
                    for si, (sheet, sh) in enumerate(sheets):
                        h = rh * sh / share
                        place(col, cx, sy, cw, h, sheet, {} if si == len(sheets) - 1 else fixed({}, ph * h / 100))
                        sy += h
                cx += cw
            y += rh

        if note:
            text(page, note, 0, y, 100, NOTE_H, 9, color="#666666", **fixed({}, ph * NOTE_H / 100))
            y += NOTE_H
        text(page, FOOTER, 0, y, 100, 100 - y, 8, color="#666666")
        card_style(base, page, header, cards)
        dl = ET.SubElement(ET.SubElement(d, "devicelayouts"), "devicelayout", name="Tablet")
        ET.SubElement(dl, "size", {"sizing-mode": "automatic"})


# Color legend under these charts: sheet -> (data source, field)
LEGENDS = {"P2 · Day-7 views by video": ("release", "format"), "P3 · Title features": ("title", "format"),
           "P4 · Top movers": ("movers", "segment"), "P4 · Where views come from": ("split", "segment")}
NAV_LABELS = ["Overview", "Releases", "Format & timing", "Moving now", "Data health"]
LEGEND_PX = 26

NO_TITLE = {"P1 · KPI"}   # tile rows that read fine without a sheet title
PAGE_BG, CARD_BG = "#f4f5f7", "#ffffff"


def card_style(base, page, header, cards):
    """Card look (style guide 2): light gray page, each chart on a white card with even
    gutters and inner padding, no borders. zone-style goes last inside each zone."""
    def style(z, **fmt):
        zs = ET.SubElement(z, "zone-style")
        for attr, value in {"border-color": "#000000", "border-style": "none", "border-width": "0", **fmt}.items():
            ET.SubElement(zs, "format", attr=attr, value=str(value))
    for z in cards:
        style(z, **{"background-color": CARD_BG, "margin": 4, "padding": 10})
    for z in base.iter("zone"):
        if z.get("type-v2") == "text" and z not in list(header.iter("zone")):
            style(z, **{"margin-left": 6, "margin-right": 6})
    style(header, **{"background-color": CARD_BG, "margin": 4, "padding": 6})
    style(page, **{"background-color": PAGE_BG, "padding": 4})
    style(base, **{"background-color": PAGE_BG})


# How each sheet fills its box on a dashboard. Long lists scroll (fit width); everything
# else fits the whole box, so charts line up edge to edge.
FIT_WIDTH = {"P2 · Release table", "P5 · Validation checks"}


def window_id(name):
    """Stable window identifier (same name -> same id, so the .twb diff stays small)."""
    return "{" + str(uuid.uuid5(uuid.NAMESPACE_URL, "dyi-window:" + name)).upper() + "}"


OPEN_PAGE = int(os.environ.get("DYI_OPEN_PAGE", "1")) - 1   # page the workbook opens on (for testing)


def build_windows(root, sheet_names):
    """Tab order and fit, as Tableau saves them: the five dashboards first (page 1 open),
    then every worksheet hidden, so viewers only see the dashboards. Same element order
    as Tableau's sample workbooks; simple-id needs the WindowsPersistSimpleIdentifiers flag."""
    wins = ET.SubElement(root, "windows", {"source-height": "30"})
    for i, (name, _, _, rows) in enumerate(PAGES):
        w = ET.SubElement(wins, "window", {"class": "dashboard", **({"maximized": "true"} if i == OPEN_PAGE else {}),
                                           "name": name})
        vps = ET.SubElement(w, "viewpoints")
        sheets = ["Data as of"] + [sh for _, cols in rows for _, col in cols for sh, _ in col]
        for sh in sorted(sheets):
            vp = ET.SubElement(vps, "viewpoint", name=sh)
            ET.SubElement(vp, "zoom", type="fit-width" if sh in FIT_WIDTH else "entire-view")
        ET.SubElement(w, "active", id="-1")
        ET.SubElement(w, "simple-id", uuid=window_id(name))
    for sh in sheet_names:
        w = ET.SubElement(wins, "window", {"class": "worksheet", "hidden": "true", "name": sh})
        cards = ET.SubElement(w, "cards")
        left = ET.SubElement(ET.SubElement(cards, "edge", name="left"), "strip", size="160")
        for c in ("pages", "filters", "marks"):
            ET.SubElement(left, "card", type=c)
        top = ET.SubElement(cards, "edge", name="top")
        for c in ("columns", "rows", "title"):
            ET.SubElement(ET.SubElement(top, "strip", size="2147483647"), "card", type=c)
        vp = ET.SubElement(w, "viewpoint")
        ET.SubElement(vp, "zoom", type="fit-width" if sh in FIT_WIDTH else "entire-view")
        ET.SubElement(w, "simple-id", uuid=window_id(sh))


# "Watch on YouTube": a menu link in the tooltip of each video bar (needs video_id on Detail)
URL_ACTIONS = [("2. Release performance", "P2 · Day-7 views by video"), ("4. What's moving now", "P4 · Top movers")]

# Cross-filtering (Power BI style): clicking a mark filters other charts on the same page.
# (page, source sheet, target data source, field, sheets to leave alone). Click again or
# click empty space to clear. The field is matched by name across data sources.
FILTER_ACTIONS = [
    ("4. What's moving now", "P4 · Top movers", "split", "segment", ["P4 · KPI: views gained"]),
    ("4. What's moving now", "P4 · Where views come from", "movers", "segment", ["P4 · KPI: views gained"]),
    ("3. Format & timing", "P3 · Shorts vs long-form", "title", "format",
     ["P3 · Publish day × hour (long-form)", "P3 · Publish day × hour (Shorts)"]),
]
# Cross-highlighting: clicking a mark highlights matching marks (by field caption) elsewhere.
HIGHLIGHT_ACTIONS = [("2. Release performance", "P2 · Day-7 views by video", "Title")]
# Clicking a channel in the Page 1 table makes it the selected channel (sets the parameter).
PARAMETER_ACTIONS = [("1. Portfolio overview", "P1 · Channel tiles", "brand_daily", "brand", P_CHANNEL)]


def build_actions(root):
    acts = ET.SubElement(root, "actions")
    n = iter(range(1, 100))
    for dash, sheet in URL_ACTIONS:
        a = ET.SubElement(acts, "action", caption="Watch on YouTube", name=f"[Action_{next(n)}_watch_on_youtube]")
        ET.SubElement(a, "activation", type="explicit")   # explicit = shown as a link in the tooltip menu
        ET.SubElement(a, "source", dashboard=dash, type="sheet", worksheet=sheet)
        ET.SubElement(a, "link", {"caption": "Watch on YouTube", "delimiter": ",", "escape": "\\",
                                  "expression": "https://www.youtube.com/watch?v=<[video_id]>",
                                  "include-null": "true", "multi-select": "false", "url-escape": "true"})
    for dash, sheet, target_ds, field, keep in FILTER_ACTIONS:
        cap = f"Filter by {caption(field).lower()} ({sheet.split(' · ')[1]})"
        a = ET.SubElement(acts, "action", caption=cap, name=f"[Action_{next(n)}_filter_{field}]")
        ET.SubElement(a, "activation", {"auto-clear": "true", "type": "on-select"})
        ET.SubElement(a, "source", dashboard=dash, type="sheet", worksheet=sheet)
        expr = f"tsl:{quote(dash, safe='')}?%5B{ds_id(target_ds)}%5D.%5B{field}%5D~s0=<[{field}]~na>"
        ET.SubElement(a, "link", {"caption": cap, "delimiter": ",", "escape": "\\", "expression": expr,
                                  "include-null": "true", "multi-select": "true", "url-escape": "true"})
        cmd = ET.SubElement(a, "command", command="tsc:tsl-filter")
        ET.SubElement(cmd, "param", name="exclude", value=",".join([sheet] + keep))
        ET.SubElement(cmd, "param", name="target", value=dash)
    for dash, sheet, field_caption in HIGHLIGHT_ACTIONS:
        a = ET.SubElement(acts, "action", caption=f"Highlight {field_caption.lower()}",
                          name=f"[Action_{next(n)}_highlight]")
        ET.SubElement(a, "activation", {"auto-clear": "true", "type": "on-select"})
        ET.SubElement(a, "source", dashboard=dash, type="sheet", worksheet=sheet)
        cmd = ET.SubElement(a, "command", command="tsc:brush")
        ET.SubElement(cmd, "param", name="exclude", value=sheet)
        ET.SubElement(cmd, "param", name="field-captions", value=field_caption)
        ET.SubElement(cmd, "param", name="target", value=dash)
    for dash, sheet, ds, field, param in PARAMETER_ACTIONS:
        a = ET.SubElement(acts, "edit-parameter-action", caption="Click a channel to select it",
                          name=f"[Action_{next(n)}_set_channel]")
        ET.SubElement(a, "activation", {"auto-clear": "true", "type": "on-select"})
        ET.SubElement(a, "source", dashboard=dash, type="sheet", worksheet=sheet)
        prm = ET.SubElement(a, "params")
        ET.SubElement(prm, "param", name="source-field", value=f"[{ds_id(ds)}].[none:{field}:nk]")
        ET.SubElement(prm, "param", name="target-parameter", value=param)


def main():
    if not DB.exists() or not any(EXPORTS.glob("*.csv")):
        sys.exit("Run python warehouse/build.py first (needs data/warehouse.duckdb and exports/).")
    schema = load_schema()
    con = duckdb.connect(str(DB), read_only=True)
    brands = [b for (b,) in con.execute("SELECT brand FROM dim_channel ORDER BY brand").fetchall()]
    con.close()

    root = ET.Element("workbook", {"source-build": "2026.3.2 (20263.26.1120.1648)",
                                   "source-platform": "mac", "version": "18.1"})
    # Format flags: features the schema only allows when declared (navigation buttons, window ids)
    man = ET.SubElement(root, "document-format-change-manifest")
    for flag in ("BasicButtonObject", "BasicButtonObjectTextSupport", "ParameterAction", "WindowsPersistSimpleIdentifiers"):
        ET.SubElement(man, flag)
    ET.SubElement(root, "preferences")
    build_datasources(root, schema, brands)
    build_actions(root)
    build_worksheets(root, schema)
    build_dashboards(root)
    build_windows(root, [ws.get("name") for ws in root.iter("worksheet")])

    ET.indent(root)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text("<?xml version='1.0' encoding='utf-8' ?>\n" + ET.tostring(root, encoding="unicode").replace(NEWLINE, "Æ&#10;"), encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}  ({len(DATASOURCES)} data sources, {len(PAGES)} dashboards)")


if __name__ == "__main__":
    main()
