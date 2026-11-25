"""Generate a starter Tableau workbook (tableau/disney_youtube_starter.twb) wired to exports/.

    python tableau/make_starter_workbook.py

What it builds (a rough first draft to polish by hand, per docs/tableau_build_guide.md):
  * one data source per CSV in exports/, with field types, friendly names and roles
  * the Channel and Moving window parameters
  * the calculated fields from guide section 4 (Is selected channel, Avg views, ...)
  * the main sheets for all five pages, each filtered to the selected channel
  * five dashboards with a header (title, Channel selector, data date) and the
    source/disclaimer footer

What it leaves for you (see the guide): relationships to dim_date/dim_channel, the
day-N pivot (Launch checkpoints), number formats, tooltips, URL/highlight actions,
fonts and final layout.

The .twb holds no data, only connections to the CSVs, so it is safe to commit.
Never commit a .twbx or .hyper (they contain the API data; both are git-ignored).
Field types are read from data/warehouse.duckdb, so run warehouse/build.py first.
"""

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

TYPE_MAP = {"VARCHAR": "string", "BIGINT": "integer", "INTEGER": "integer", "HUGEINT": "integer",
            "DOUBLE": "real", "FLOAT": "real", "DATE": "date", "TIMESTAMP": "datetime", "BOOLEAN": "boolean"}

# Numbers that are categories, not amounts (guide section 3.4)
NUMERIC_DIMENSIONS = {"publish_hour_pt", "publish_day_of_week_num_pt", "segment_order", "rank_day_7_in_channel",
                      "rank_last_day_in_channel", "rank_7d_in_channel", "ci_run_id", "lookback_days"}
STRING_IDS = {"ci_run_id"}

CAPTIONS = {  # friendly names (style guide, section 9); everything else gets sentence case
    "brand": "Channel", "subscribers": "Subscribers (rounded)", "subscribers_gained": "Subscribers gained",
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
            ET.SubElement(d, "column", caption=caption(name), datatype=dtype, name=f"[{name}]", role=role, type=typ)
        for cid, ccap, dtype, role, typ, formula in CALCS.get(key, []):
            c = ET.SubElement(d, "column", caption=ccap, datatype=dtype, name=f"[{cid}]", role=role, type=typ)
            ET.SubElement(c, "calculation", {"class": "tableau", "formula": formula})


# ---------------------------------------------------------------- worksheets

DERIV = {"none": "None", "sum": "Sum", "min": "Min", "max": "Max", "usr": "User", "avg": "Avg"}
TYPES = {"nk": "nominal", "ok": "ordinal", "qk": "quantitative"}


def inst(field, deriv="none", typ="nk"):
    return (field, deriv, typ)


def inst_name(i):
    return f"[{i[1]}:{i[0]}:{i[2]}]"


def ref(key, i):
    return f"[{ds_id(key)}].{inst_name(i)}"


def worksheet(parent, name, key, schema, mark, rows=(), cols=(), filters=(), color=None, text=(), size=None,
              detail=(), sort=None, colormap=None, color_palette=None):
    ws = ET.SubElement(parent, "worksheet", name=name)
    table = ET.SubElement(ws, "table")
    view = ET.SubElement(table, "view")
    dsl = ET.SubElement(view, "datasources")
    uses_params = key in CALCS and any("[Parameters]" in c[5] for c in CALCS[key])
    if uses_params:
        ET.SubElement(dsl, "datasource", caption="Parameters", name="Parameters")
    ET.SubElement(dsl, "datasource", caption=dict((k, c) for k, c, _ in DATASOURCES)[key], name=ds_id(key))

    if uses_params:
        pdeps = ET.SubElement(view, "datasource-dependencies", datasource="Parameters")
        for pid, cap, default in [("Parameter 1", "Channel", "Disney"), ("Parameter 2", "Moving window", "Last day")]:
            c = ET.SubElement(pdeps, "column", caption=cap, datatype="string", name=f"[{pid}]",
                              **{"param-domain-type": "list"}, role="measure", type="nominal", value=f'"{default}"')
            ET.SubElement(c, "calculation", {"class": "tableau", "formula": f'"{default}"'})

    used = [i for i in [*rows, *cols, *[f[0] for f in filters], color, *text, size, *detail,
                        *(sort[2:3] if sort else [])] if i]
    deps = ET.SubElement(view, "datasource-dependencies", datasource=ds_id(key))
    for name, dtype in schema[key]:
        role, typ = field_role(name, dtype)
        ET.SubElement(deps, "column", caption=caption(name), datatype=dtype, name=f"[{name}]", role=role, type=typ)
    for cid, ccap, dtype, role, typ, formula in CALCS.get(key, []):
        c = ET.SubElement(deps, "column", caption=ccap, datatype=dtype, name=f"[{cid}]", role=role, type=typ)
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
    if color is not None and (colormap or color_palette):
        rule = ET.SubElement(style, "style-rule", element="mark")
        if colormap:
            enc = ET.SubElement(rule, "encoding", attr="color", field=ref(key, color), type="palette")
            for value, hexv in colormap.items():
                m = ET.SubElement(enc, "map", to=hexv)
                ET.SubElement(m, "bucket").text = f'"{value}"'
        else:
            ET.SubElement(rule, "encoding", attr="color", field=ref(key, color),
                          palette=color_palette, type="interpolated")

    panes = ET.SubElement(table, "panes")
    pane = ET.SubElement(panes, "pane", {"selection-relaxation-option": "selection-relaxation-allow"})
    pv = ET.SubElement(pane, "view")
    ET.SubElement(pv, "breakdown", value="auto")
    ET.SubElement(pane, "mark", {"class": mark})
    if color or text or size or detail:
        enc = ET.SubElement(pane, "encodings")
        if color:
            ET.SubElement(enc, "color", column=ref(key, color))
        if size:
            ET.SubElement(enc, "size", column=ref(key, size))
        for t in text:
            ET.SubElement(enc, "text", column=ref(key, t))
        for d in detail:
            ET.SubElement(enc, "lod", column=ref(key, d))
    ET.SubElement(table, "rows").text = " / ".join(ref(key, r) for r in rows) if rows else None
    ET.SubElement(table, "cols").text = " / ".join(ref(key, c) for c in cols) if cols else None
    return name


def build_worksheets(root, schema):
    wss = ET.SubElement(root, "worksheets")
    W = lambda *a, **k: worksheet(wss, *a, schema=schema, **k)  # noqa: E731
    sel = inst("Calc_is_selected")
    selected = [(sel, "true")]

    # Shared header sheet
    W("Data as of", "build", mark="Text", text=[inst("last_snapshot", "none", "ok")])

    # Page 1
    W("P1 · Channel tiles", "brand_daily", mark="Text",
      cols=[inst("brand")], filters=[(inst("Calc_latest"), "true")],
      text=[inst("subscribers", "sum", "qk"), inst("total_views", "sum", "qk"),
            inst("video_count", "sum", "qk"), inst("total_views_gained", "sum", "qk")])
    W("P1 · Subscribers trend", "brand_daily", mark="Line", filters=selected,
      cols=[inst("snapshot_date", "none", "qk")], rows=[inst("subscribers", "sum", "qk")])
    W("P1 · Daily views gained", "brand_daily", mark="Bar", filters=selected,
      cols=[inst("snapshot_date", "none", "ok")], rows=[inst("total_views_gained", "sum", "qk")])
    W("P1 · Videos added", "brand_daily", mark="Bar", filters=selected,
      cols=[inst("snapshot_date", "none", "ok")], rows=[inst("videos_added", "sum", "qk")])

    # Page 2
    W("P2 · Day-7 views by video", "release", mark="Bar",
      filters=selected + [(inst("Calc_has_d7"), "true")],
      rows=[inst("title")], cols=[inst("views_day_7", "sum", "qk")],
      sort=(inst("title"), "ASC", inst("rank_day_7_in_channel", "min", "qk")),
      color=inst("format"), colormap=FORMAT_COLORS, detail=[inst("Calc_link")])
    W("P2 · Release table", "release", mark="Text", filters=selected,
      rows=[inst("title"), inst("content_type"), inst("published_date_utc", "none", "ok")],
      text=[inst("views_day_1", "sum", "qk"), inst("views_day_7", "sum", "qk"), inst("latest_views", "sum", "qk")])

    # Page 3
    W("P3 · Shorts vs long-form", "format", mark="Bar", filters=selected,
      rows=[inst("format")], cols=[inst("Calc_avg_views", "usr", "qk")],
      color=inst("format"), colormap=FORMAT_COLORS, text=[inst("n_videos", "sum", "qk")])
    W("P3 · Publish day × hour", "timing", mark="Square",
      filters=selected + [(inst("Calc_enough", "usr", "nk"), "true")],
      rows=[inst("format"), inst("publish_day_of_week_pt")], cols=[inst("publish_hour_pt", "none", "ok")],
      sort=(inst("publish_day_of_week_pt"), "ASC", inst("publish_day_of_week_num_pt", "min", "qk")),
      color=inst("Calc_avg_views", "usr", "qk"), color_palette="DYI Sequential Blue")
    W("P3 · Title features", "title", mark="Bar", filters=selected,
      rows=[inst("feature"), inst("feature_value")], cols=[inst("format"), inst("Calc_avg_views", "usr", "qk")],
      color=inst("format"), colormap=FORMAT_COLORS)

    # Page 4
    W("P4 · KPI: views gained", "brand_daily", mark="Text",
      filters=selected + [(inst("Calc_latest"), "true")],
      text=[inst("total_views_gained", "sum", "qk"), inst("tracked_views_gained", "sum", "qk")])
    W("P4 · Top movers", "movers", mark="Bar", filters=selected + [(inst("Calc_top15"), "true")],
      rows=[inst("title")], cols=[inst("Calc_win_views", "sum", "qk")],
      sort=(inst("title"), "ASC", inst("Calc_win_rank", "min", "qk")),
      color=inst("segment"), colormap=SEGMENT_COLORS, detail=[inst("Calc_link")])
    W("P4 · Where views come from", "split", mark="Bar", filters=selected,
      cols=[inst("snapshot_date", "none", "ok")], rows=[inst("views_gained", "sum", "qk")],
      color=inst("segment"), colormap=SEGMENT_COLORS)

    # Page 5
    W("P5 · KPI tiles", "build", mark="Text",
      text=[inst("last_snapshot", "none", "ok"), inst("snapshot_days", "sum", "qk"),
            inst("refresh_or_remove_by", "none", "ok"), inst("Calc_days_left", "sum", "qk")])
    W("P5 · Validation checks", "validation", mark="Text",
      rows=[inst("Calc_status_label"), inst("check")], text=[inst("detail")],
      color=inst("status"), colormap=STATUS_COLORS)
    W("P5 · Retention timeline", "inventory", mark="Bar",
      rows=[inst("snapshot_date", "none", "ok")], cols=[inst("snapshot_date", "none", "qk")],
      size=inst("Calc_days_stored", "sum", "qk"))
    W("P5 · Quota per run", "runs", mark="Bar",
      cols=[inst("run_ts_utc", "none", "qk")], rows=[inst("quota_units_est", "sum", "qk")],
      color=inst("source"), colormap=SOURCE_COLORS)


# ---------------------------------------------------------------- dashboards

FOOTER = ("Source: YouTube Data API · Independent portfolio project, not affiliated with, sponsored by, "
          "or endorsed by The Walt Disney Company or any of its brands. · Built with Claude Code")

PAGES = [
    ("1. Portfolio overview", True, None, [
        ("P1 · Channel tiles", 0, 10, 100, 28),
        ("P1 · Subscribers trend", 0, 38, 50, 40),
        ("P1 · Daily views gained", 50, 38, 50, 40),
        ("P1 · Videos added", 0, 78, 100, 16)]),
    ("2. Release performance", True, "Day N = first daily snapshot at least N days after publish. Videos "
     "published before tracking began (Nov 25, 2026) only have later checkpoints.", [
        ("P2 · Day-7 views by video", 0, 10, 60, 80),
        ("P2 · Release table", 60, 10, 40, 80)]),
    ("3. Format & timing", True, "Compares videos published 7-365 days ago. Associations, not causes. "
     "Day-x-hour cells with fewer than 3 videos are hidden.", [
        ("P3 · Shorts vs long-form", 0, 10, 40, 30),
        ("P3 · Title features", 0, 40, 40, 50),
        ("P3 · Publish day × hour", 40, 10, 60, 80)]),
    ("4. What's moving now", True, "'Untracked older catalog' = channel views gained minus the videos this "
     "project tracks. Channel and video totals update at slightly different times: read it across several days.", [
        ("P4 · KPI: views gained", 0, 10, 100, 12),
        ("P4 · Top movers", 0, 22, 55, 68),
        ("P4 · Where views come from", 55, 22, 45, 68)]),
    ("5. Data health", False, "Pipeline metadata, not YouTube statistics. Each snapshot day is deleted 30 "
     "days after it was taken (YouTube API policy).", [
        ("P5 · KPI tiles", 0, 10, 100, 12),
        ("P5 · Validation checks", 0, 22, 55, 68),
        ("P5 · Retention timeline", 55, 22, 45, 34),
        ("P5 · Quota per run", 55, 56, 45, 34)]),
]


def build_dashboards(root):
    dbs = ET.SubElement(root, "dashboards")
    zid = iter(range(1, 10_000))
    k = 1000  # percent -> Tableau's 100,000-unit grid
    for name, has_channel, note, sheets in PAGES:
        d = ET.SubElement(dbs, "dashboard", name=name)
        ET.SubElement(d, "style")
        ET.SubElement(d, "size", maxheight="800", maxwidth="1200", minheight="800", minwidth="1200", **{"sizing-mode": "fixed"})
        # Dashboards list the data sources their controls use (here, the parameters)
        dsl = ET.SubElement(d, "datasources")
        ET.SubElement(dsl, "datasource", caption="Parameters", name="Parameters")
        deps = ET.SubElement(d, "datasource-dependencies", datasource="Parameters")
        for pid, cap, default in [("Parameter 1", "Channel", "Disney"), ("Parameter 2", "Moving window", "Last day")]:
            c = ET.SubElement(deps, "column", caption=cap, datatype="string", name=f"[{pid}]",
                              **{"param-domain-type": "list"}, role="measure", type="nominal", value=f'"{default}"')
            ET.SubElement(c, "calculation", {"class": "tableau", "formula": f'"{default}"'})
        zones = ET.SubElement(d, "zones")
        base = ET.SubElement(zones, "zone", h="100000", id=str(next(zid)), **{"type-v2": "layout-basic"}, w="100000", x="0", y="0")

        def text_zone(txt, x, y, w, h, size, bold=False, color="#191919"):
            z = ET.SubElement(base, "zone", h=str(h * k), id=str(next(zid)), **{"type-v2": "text"}, w=str(w * k),
                              x=str(x * k), y=str(y * k))
            ft = ET.SubElement(z, "formatted-text")
            run = ET.SubElement(ft, "run", fontcolor=color, fontsize=str(size))
            if bold:
                run.set("bold", "true")
            run.text = txt

        text_zone(name.split(". ", 1)[1], 0, 0, 45, 9, 20, bold=True)
        if has_channel:
            ET.SubElement(base, "zone", h=str(9 * k), id=str(next(zid)), mode="compact", param=P_CHANNEL,
                          **{"type-v2": "paramctrl"}, w=str(20 * k), x=str(45 * k), y="0")
        if name.startswith("4."):
            ET.SubElement(base, "zone", h=str(9 * k), id=str(next(zid)), mode="radiolist", param=P_WINDOW,
                          **{"type-v2": "paramctrl"}, w=str(15 * k), x=str(65 * k), y="0")
        ET.SubElement(base, "zone", h=str(9 * k), id=str(next(zid)), name="Data as of",
                      w=str(20 * k), x=str(80 * k), y="0")
        for sheet, x, y, w, h in sheets:
            ET.SubElement(base, "zone", h=str(h * k), id=str(next(zid)), name=sheet,
                          w=str(w * k), x=str(x * k), y=str(y * k))
        if note:
            text_zone(note, 0, 90, 100, 4, 9, color="#666666")
        text_zone(FOOTER, 0, 94, 100, 6, 8, color="#666666")
        dl = ET.SubElement(ET.SubElement(d, "devicelayouts"), "devicelayout", name="Tablet")
        ET.SubElement(dl, "size", {"sizing-mode": "automatic"})


def main():
    if not DB.exists() or not any(EXPORTS.glob("*.csv")):
        sys.exit("Run python warehouse/build.py first (needs data/warehouse.duckdb and exports/).")
    schema = load_schema()
    con = duckdb.connect(str(DB), read_only=True)
    brands = [b for (b,) in con.execute("SELECT brand FROM dim_channel ORDER BY brand").fetchall()]
    con.close()

    root = ET.Element("workbook", {"source-build": "2026.3.2 (20263.26.1120.1648)",
                                   "source-platform": "mac", "version": "18.1"})
    ET.SubElement(root, "preferences")
    build_datasources(root, schema, brands)
    build_worksheets(root, schema)
    build_dashboards(root)

    ET.indent(root)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text("<?xml version='1.0' encoding='utf-8' ?>\n" + ET.tostring(root, encoding="unicode"), encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}  ({len(DATASOURCES)} data sources, {len(PAGES)} dashboards)")


if __name__ == "__main__":
    main()
