# Tableau build guide

Step-by-step instructions for building the five-page dashboard in **Tableau Public** (free, macOS) from the CSVs in `exports/`.
Every visual rule (colors, number formats, layout, naming) is in [dashboard_ux_style_guide.md](dashboard_ux_style_guide.md). Every column is defined in [data_dictionary.md](data_dictionary.md).

> **Why Tableau instead of Power BI:** the brief asked for Power BI Desktop, which is Windows-only. Tableau Public runs on a Mac, is free, and publishes a shareable link. [Section 9](#9-power-bi-concepts-mapped-to-tableau) maps each Power BI idea from the brief (star schema, DAX measures, Import vs. DirectQuery) to its Tableau equivalent.

**Contents**
1. [Before you start](#1-before-you-start)
2. [Rules every sheet must follow](#2-rules-every-sheet-must-follow-api-policy)
3. [Connect the data](#3-connect-the-data)
4. [Shared parameter and calculated fields](#4-shared-parameter-and-calculated-fields)
5. [Dashboard shell (header and footer)](#5-dashboard-shell-header-and-footer)
6. [The five pages](#6-the-five-pages)
7. [Publish to Tableau Public](#7-publish-to-tableau-public)
8. [Refresh every week, and the 30-day rule](#8-refresh-every-week-and-the-30-day-rule)
9. [Power BI concepts mapped to Tableau](#9-power-bi-concepts-mapped-to-tableau)
10. [Performance optimization](#10-performance-optimization)
11. [Pre-publish checklist](#11-pre-publish-checklist)

---

## 1. Before you start

> **Shortcut: starter workbook.** `python tableau/make_starter_workbook.py` writes `tableau/disney_youtube_starter.twb`: all data sources connected, field names and types set, the Channel and Moving window parameters, the section 4 calculated fields, the main sheets for all five pages (each filtered to the selected channel), and five dashboards with header and footer. Open it with `open tableau/disney_youtube_starter.twb`. It is a rough draft: you still add the relationships (3.2), the checkpoint pivot (3.3), number formats, tooltips, actions and the final layout. When you save your polished version, save it as a **.twb** (connections only) if it goes in git. Never commit a .twbx, which packages the data. On Tableau Desktop (instead of Tableau Public), publish with **Server → Tableau Public → Save to Tableau Public As…**, and the palette file goes in `~/Documents/My Tableau Repository/`.

1. **Install Tableau Public** (you do this): download it from public.tableau.com, install it, and sign in with your free Tableau Public account.
2. **Install the color palettes:** copy `docs/tableau/Preferences.tps` into `~/Documents/My Tableau Public Repository/`, then restart Tableau Public. In the Terminal app:
   ```bash
   cp ~/disney-youtube-intelligence/docs/tableau/Preferences.tps ~/Documents/"My Tableau Public Repository"/
   ```
   (That folder is created the first time Tableau Public opens. If a `Preferences.tps` is already there, tell Claude and we'll merge them instead.)
3. **Build fresh exports.** In the Terminal app:
   ```bash
   cd ~/disney-youtube-intelligence && source .venv/bin/activate && python warehouse/build.py --pull
   ```
   The last lines list each CSV and say when the published dashboard must be refreshed or taken down. `exports/` is only rewritten when all validation checks pass.
4. **Wait for data where needed.** Page 4 ("What's moving now") and the trend charts need at least 2 snapshot days. The day-7 charts fill in about a week after tracking started (2026-11-25). You can build every sheet now; the charts fill in as data arrives.

## 2. Rules every sheet must follow (API policy)

These come from the README [Data policy](../README.md#data-policy). Check every sheet against them before publishing.

| Rule | What it means in Tableau |
|---|---|
| **One channel at a time** | Every chart is filtered to the single channel chosen in the **Channel** parameter (section 4). Never add an "All" option, and never total or average across channels. The only multi-channel view is the Page 1 tile grid, which shows each channel's own numbers side by side, in alphabetical order, with no totals. |
| **No cross-channel rankings** | Never sort channels by a value. Rankings (e.g. "top 15 videos") are only within the selected channel. |
| **No derived metrics** | Only raw counts, increases (`*_gained`) and simple averages. **Do not create** engagement rate, likes per view, % growth, week-over-week %, share of total, or any score or index, even as a calculated field or tooltip. |
| **Cite the source** | Every page footer says **"Source: YouTube Data API"**, the data date, and the disclaimer (section 5). |
| **30-day limit** | The published workbook holds a copy of the data, so it must be refreshed or taken down by the `refresh_or_remove_by` date (section 8). Turn off "allow download" when publishing (section 7). |
| **No logos** | No Disney, brand or YouTube logos or artwork. Text only. |

## 3. Connect the data

All CSVs are in `~/disney-youtube-intelligence/exports/`. Each page uses its own data source (one mart). The marts are already denormalized (brand and title are copied in), so most pages don't need joins. Pages 1 and 2 also use **relationships** to show the star schema.

### 3.1 Create the data sources

On the Start page, choose **Connect → To a File → Text file**, then pick the first CSV. For each later one, use **Data → New Data Source → Text file**.

| Data source name (rename it: right-click → Rename) | CSV(s) | Used on |
|---|---|---|
| `Brand daily` | `mart_brand_daily.csv`, related to `dim_date.csv` | Page 1 |
| `Channels` | `dim_channel.csv` | Page 1 tiles, Channel parameter |
| `Release performance` | `mart_video_first_n_days.csv`, related to `dim_channel.csv` | Page 2 |
| `Release checkpoints` | `mart_video_first_n_days.csv` (pivoted, see 3.3) | Page 2 |
| `Format performance` | `mart_format_performance.csv` | Page 3 |
| `Title features` | `mart_title_features.csv` | Page 3 |
| `Publish timing` | `mart_publish_timing.csv` | Page 3 |
| `Video movers` | `mart_video_movers.csv` | Page 4 |
| `Channel views split` | `mart_channel_views_split.csv` | Page 4 |
| `Build` | `meta_build.csv` | Footer on every page, Page 5 |
| `Validation` | `meta_validation.csv` | Page 5 |
| `Snapshot inventory` | `meta_snapshot_inventory.csv` | Page 5 |
| `Pipeline runs` | `meta_runs.csv` | Page 5 |

### 3.2 Relationships (the star schema)

In the `Brand daily` source, drag `dim_date.csv` onto the canvas next to `mart_brand_daily.csv`. Tableau draws a line ("noodle") between them. Click it and set **snapshot_date = date_key**. In `Release performance`, relate `dim_channel.csv` on **channel_id = channel_id**.

Relationships are Tableau's version of Power BI model relationships: tables stay separate, and Tableau joins them only when a sheet uses fields from both, at the right level of detail. A flat join would repeat channel fields on every video row.

### 3.3 Pivot the day-N checkpoints

In `Release checkpoints`: in the data grid, select the columns `views_day_1`, `views_day_3`, `views_day_7`, `views_day_14`, `views_day_28` (hold Cmd), right-click → **Pivot**. Rename `Pivot Field Names` to **Checkpoint** and `Pivot Field Values` to **Views at checkpoint**. Then create this calculated field to get the checkpoint as a number for the x-axis:
```
// Checkpoint day
INT(REPLACE([Checkpoint], "views_day_", ""))
```

### 3.4 Check the field types

Tableau guesses types from the CSV. In the data grid, click the type icon above a column to change it.
- `video_id`, `channel_id`, `ci_run_id` → **String** (some IDs could otherwise be read as numbers).
- Every `*_date`, `date_key`, `delete_on`, `refresh_or_remove_by` → **Date**. Every `*_utc`, `snapshot_ts_utc`, `run_ts_utc` → **Date & Time**.
- `publish_hour_pt`, `publish_day_of_week_num_pt`, `segment_order`, `rank_*` → convert to **Dimension** (drag them to the Dimensions area) so they don't get summed.

Then in each data source's Data pane, set friendly names (style guide, "Naming") and default number formats (right-click a measure → **Default Properties → Number Format**).

## 4. Shared parameter and calculated fields

### 4.1 Channel parameter (one channel at a time)

1. In the `Channels` data pane, right-click `brand` → **Create → Parameter**.
2. Name: **Channel**. Data type: String. Allowable values: **List**. Under "When workbook opens", choose **brand** from `Channels`, so the list updates itself if channels change. Current value: **Disney**.
3. In **every** data source except the `Meta` ones, create this calculated field and drag it to **Filters** on each sheet, set to **True**:
   ```
   // Is selected channel
   [brand] = [Channel]
   ```
4. On each dashboard, right-click the parameter → **Show Parameter**. Place it top left (style guide, "Layout").

A parameter is a single-value control with no "All" option, so no chart can ever add up channels by accident. That's why it's used instead of a normal filter.

### 4.2 Calculated fields

All of these are re-aggregations, labels or links. None creates a new metric. Make each one in the data source named in the comment (**Analysis → Create Calculated Field**).

```
// Is latest snapshot   (Brand daily, Video movers, Channel views split)
[snapshot_date] = {FIXED : MAX([snapshot_date])}
```
For `Video movers`, the table already holds only the latest day; use `[as_of_date]` in titles instead.

```
// Avg views   (Format performance, Title features, Publish timing)
// Re-aggregates correctly at any level. Never AVG([avg_views]).
SUM([sum_views]) / SUM([n_videos])

// Avg views at day 7   (same three sources)
SUM([sum_views_day_7]) / SUM([n_with_day_7])

// Enough videos   (Publish timing): filter to True to hide 1-2 video cells
SUM([n_videos]) >= 3
```

```
// Video link   (Release performance, Video movers)
"https://www.youtube.com/watch?v=" + [video_id]

// Day-7 age note   (Release performance): tooltip only
"Day-7 value taken " + STR(ROUND([age_hours_day_7] / 24, 1)) + " days after publish"
```

```
// Moving window   (parameter: String, List = "Last day", "Last 7 days"; default "Last day")

// Views gained (window)   (Video movers)
IF [Moving window] = "Last day" THEN [views_gained_last_day] ELSE [views_gained_7d] END

// Rank in channel (window)   (Video movers)
IF [Moving window] = "Last day" THEN [rank_last_day_in_channel] ELSE [rank_7d_in_channel] END
```

```
// Days until refresh deadline   (Build). TODAY() is evaluated when someone views the page.
DATEDIFF('day', TODAY(), [refresh_or_remove_by])

// Status label   (Validation): never color alone
CASE [status] WHEN "PASS" THEN "✓ Pass" WHEN "WARN" THEN "! Warn" WHEN "FAIL" THEN "✕ Fail" END
```

**Do not create** (API policy): engagement rate, likes/views, % change, week-over-week growth, share of channel views, rank across channels, or a predicted/forecast value. Don't use Tableau's built-in **Forecast** or "Percent of Total" quick table calculation either.

## 5. Dashboard shell (header and footer)

Build one dashboard first, then duplicate it (right-click the tab → **Duplicate**) for each page so all five share the same shell.

1. **New Dashboard.** Size: **Fixed, 1200 × 800** (Tableau Public's default viewer fits this without scrolling).
2. **Header** (horizontal container, top): page title (Text object) · Channel parameter · page-specific filters · "Data as of" sheet (below).
3. **Footer** (horizontal container, bottom, 40 px): a sheet from the `Build` source, Text mark, with this text (Marks → Text → `...`):
   ```
   Source: YouTube Data API · Data as of <MAX(last_snapshot)> (UTC) · Built with Claude Code
   Independent portfolio project, not affiliated with, sponsored by, or endorsed by The Walt Disney Company or any of its brands.
   ```
   Insert `last_snapshot` with **Insert → `MAX(last_snapshot)`** so the date updates on every refresh.
4. **Navigation:** add a **Navigation** button per page (Objects → Navigation) in the header, so viewers can move between pages without the tab strip.

## 6. The five pages

For each page: the question it answers, then each sheet with its marks. Sheet names follow the style guide's naming rule (`P<page> · <what it shows>`).

### Page 1: Portfolio overview
*Question: how big is each channel, and how is the selected channel trending?*

| Sheet | Source | Build |
|---|---|---|
| `P1 · Channel tiles` | Brand daily | Filter **Is latest snapshot = True**. Columns: `brand` (sort **alphabetical**, never by a value). Text mark showing Subscribers, Total views, Public videos and Views gained (last day), formatted as in the style guide's KPI tile rule. No Channel filter on this sheet: it's the only all-channel view, with each channel's own numbers and no totals. Highlight the selected channel by putting `Is selected channel` on Color (selected = slot 1 blue, others = gray). |
| `P1 · Subscribers trend` | Brand daily | Filter Is selected channel. Columns: `snapshot_date` (exact date, continuous). Rows: `SUM(subscribers)`. Line, 2 px. Note in the subtitle: "YouTube rounds subscriber counts to 3 significant figures." |
| `P1 · Daily views gained` | Brand daily | Filter Is selected channel. Columns: `snapshot_date`. Rows: `SUM(total_views_gained)`. Bars. Tooltip includes `days_since_prev_snapshot` ("covers N days" when > 1). |
| `P1 · Videos added` | Brand daily | Filter Is selected channel. Bars of `SUM(videos_added)` by day. |

Layout: tiles across the top (2 rows of 5), the two trends side by side below, videos added as a small strip.

### Page 2: Release performance
*Question: which of this channel's recent releases started strongest?*

| Sheet | Source | Build |
|---|---|---|
| `P2 · Day-7 views by video` | Release performance | Filters: Is selected channel; `views_day_7` not null; `content_type` (show as a multi-select dropdown in the header, default Trailer + Teaser). Rows: `title`, sorted by `rank_day_7_in_channel` ascending. Columns: `SUM(views_day_7)`. Horizontal bars, slot 1 blue. Label the top 3 only. Tooltip: rank in channel, published date, views at day 1/3/14, Day-7 age note. |
| `P2 · Launch checkpoints` | Release checkpoints | Filter Is selected channel. Columns: `Checkpoint day` (continuous). Rows: `SUM(Views at checkpoint)`. Line with markers, Detail: `title`. Gray lines, and the video selected in the bar chart highlighted in slot 1 blue (action below). |
| `P2 · Release table` | Release performance | The table view of the same data (accessibility): title, content type, published, views day 1/3/7/14, latest views. |

Actions (**Dashboard → Actions → Add Action**):
- **Highlight**: select a bar in `P2 · Day-7 views by video` → highlight the same `title` in `P2 · Launch checkpoints`.
- **Go to URL**: menu action on both sheets → `<Video link>`, label "Watch on YouTube". Linking back to the video is good practice under the API policy.

Caveat text under the chart: "Day N = first daily snapshot at least N days after publish. Videos published before tracking began (Nov 25, 2026) only have later checkpoints."

### Page 3: Format & timing
*Question: within this channel, what formats, titles and publish times go with more views?*

| Sheet | Source | Build |
|---|---|---|
| `P3 · Shorts vs long-form` | Format performance | Filter Is selected channel. Rows: `format`. Columns: `Avg views at day 7` (switch to `Avg views` when `n_with_day_7` is small; show `SUM(n_videos)` as a label "n = …"). Color: Long-form = slot 1, Short = slot 2. |
| `P3 · Publish day × hour` | Publish timing | Filters: Is selected channel, `format` (single-select), **Enough videos = True**. Columns: `publish_hour_pt` (0-23). Rows: `publish_day_of_week_pt`, sorted by `publish_day_of_week_num_pt`. Square mark, color = `Avg views` on **DYI Sequential Blue**. Tooltip shows n. Axis title: "Hour published (Pacific time)". |
| `P3 · Title features` | Title features | Filters: Is selected channel, `format`, `feature` (single-select dropdown). Rows: `feature_value`. Columns: `Avg views`. Bars with "n = …" labels. Subtitle: "Associations, not causes." |

Footnote: "Compares videos published 7-365 days ago. Lifetime views depend on age, so day-7 views are the fairer comparison."

### Page 4: What's moving now
*Question: which of this channel's videos are gaining views right now, and where do its daily views come from?*

| Sheet | Source | Build |
|---|---|---|
| `P4 · KPI: views gained` | Brand daily | Filters: Is selected channel, Is latest snapshot. Two tiles: channel views gained last day (`total_views_gained`), and views gained by tracked videos (`tracked_views_gained`). |
| `P4 · Top movers` | Video movers | Filters: Is selected channel, **Rank in channel (window) ≤ 15**. Rows: `title`, sorted by Rank in channel (window). Columns: `Views gained (window)`. Color: `segment` (New release = slot 1, All-time top 50 = slot 2, Other recent = slot 3). Show the **Moving window** parameter in the header. Tooltip: latest views, days since publish, Avg daily views (`avg_daily_views_7d`), `days_covered_7d`. Go to URL action as on Page 2. |
| `P4 · Where views come from` | Channel views split | Filter Is selected channel. Columns: `snapshot_date` (exact date). Rows: `SUM(views_gained)`. Stacked bars, Color: `segment`, sorted by `segment_order` (Untracked older catalog = neutral gray, at the top of the stack). Show absolute views, not percentages (a share of total is a ratio). |

Caveat text: "'Untracked older catalog' = the channel's total daily views minus the videos this project tracks. YouTube updates channel and video totals at slightly different times, so read it across several days, not one."

### Page 5: Data health
*Question: is the data fresh, valid and inside the 30-day limit?*

This page shows pipeline metadata, not YouTube statistics, so it has no Channel filter.

| Sheet | Source | Build |
|---|---|---|
| `P5 · KPI tiles` | Build + Validation | Tiles: Last snapshot (`last_snapshot`), Days of history (`snapshot_days`), Refresh or remove by (`refresh_or_remove_by`, with `Days until refresh deadline` underneath), Checks passing (`COUNTD` of PASS checks "of" all checks). |
| `P5 · Validation checks` | Validation | Table: `Status label`, `check`, `detail`. Color the status label with **DYI Status** (Pass green, Warn amber, Fail red). The icon and the word carry the meaning; color only reinforces it. |
| `P5 · Retention timeline` | Snapshot inventory | Gantt bar per `snapshot_date` from `snapshot_date` to `delete_on` (Size = `DATEDIFF('day', [snapshot_date], [delete_on])`). Reference line at `TODAY()`, labeled "Today". Shows every stored day and when it gets deleted. |
| `P5 · Quota per run` | Pipeline runs | Columns: `run_ts_utc` (exact date & time). Rows: `SUM(quota_units_est)`. Bars, Color: `source` (cloud = slot 1, local = slot 2). Constant reference line at 10,000, labeled "Daily quota". Tooltip: mode, videos returned, errors. |

## 7. Publish to Tableau Public

1. Hide unused fields first: in each data source's Data pane menu (▾) → **Hide All Unused Fields**. This makes the extract smaller and keeps unused YouTube data off the web.
2. **File → Save to Tableau Public As…**, name: **Disney Brand YouTube Intelligence**. Tableau Public stores the data as an extract inside the workbook.
3. When it opens in the browser: open the viz's settings and **turn off the option that lets others download the workbook and its data** (the label mentions "download"; it changes between versions). People can still view the dashboard, but they can't download the copy of the API data.
4. In the viz description, paste the disclaimer from the README and: "Data refreshed weekly; each published copy is replaced or removed within 30 days of its oldest data (YouTube API policy)."
5. Copy the viz link into the README "Dashboard" section.

**About screenshots:** a screenshot of the dashboard shows YouTube statistics, and anything committed to git is stored forever. To follow the 30-day rule strictly, the README links to the live viz instead of embedding screenshots. If screenshots are wanted later, keep them out of git (or blur the numbers).

## 8. Refresh every week, and the 30-day rule

Tableau Public can't refresh CSV data by itself, so you refresh by hand. Once a week (any day, about 10 minutes):

1. In the Terminal app: `cd ~/disney-youtube-intelligence && source .venv/bin/activate && python warehouse/build.py --pull`
2. In Tableau Public: **File → Open from Tableau Public** and open the workbook.
3. **Data → Refresh All Extracts** (or for each data source: **Data → `<source>` → Refresh**). If Tableau asks where the CSVs are, point it to `exports/`.
4. Check that the footer's "Data as of" date moved and Page 5 shows all checks passing.
5. **File → Save to Tableau Public** (same name, so the link stays the same).

**Hard deadline:** the build prints `refresh_or_remove_by`, and Page 5 shows it. If you can't refresh by that date, **take the viz down** (on your profile, open it and delete it, or make it hidden) before the date. Put a calendar reminder 2 days before the deadline after every refresh.

## 9. Power BI concepts mapped to Tableau

| Brief's Power BI idea | Tableau equivalent used here | Notes |
|---|---|---|
| Star schema in the model view | **Relationships** (logical layer) | `mart_brand_daily → dim_date`, `mart_video_first_n_days → dim_channel` (section 3.2). The full star schema lives in DuckDB (`docs/warehouse.md`). |
| DAX measures | **Calculated fields** + aggregation | e.g. `SUM([sum_views]) / SUM([n_videos])` works like a DAX `DIVIDE(SUM(...), SUM(...))` measure: it's evaluated at whatever level the view is at. |
| DAX `CALCULATE` with filter context | **LOD expressions** | `{FIXED : MAX([snapshot_date])}` ignores the view's filters, like `CALCULATE(MAX(...), ALL(...))`. |
| Slicer | **Parameter** (single value) or **filter** | A parameter is used for Channel so no view can total channels. |
| Import mode | **Extract** (Hyper) | Data is copied into the workbook and compressed by column. Tableau Public always publishes extracts. |
| DirectQuery | **Live connection** | Queries the source each time. Not possible on Tableau Public, and not needed at this data size. |
| Power Query transformations | Done **upstream in SQL** (`warehouse/sql/`) | One definition of every metric, tested by `validate.py`. Only the day-N pivot is done in Tableau, to show the feature. |
| Scheduled refresh | Manual weekly refresh (section 8) | Tableau Public only auto-refreshes some cloud sources (e.g. Google Sheets), and uploading API data to another cloud would add another copy to track. |
| Brief's "engagement rate" and "WoW growth" measures | **Not built** | Derived metrics are against the YouTube API policy (README). Absolute weekly increases are shown instead. |

## 10. Performance optimization

| Technique | What was done | Why it's faster |
|---|---|---|
| **Pre-aggregated marts instead of the raw fact** | Tableau reads 10 to ~5,300 rows per source instead of the ~5,300-rows-per-day fact table (which grows to ~160k rows over 30 days). | Fewer rows to scan, and every aggregation was done once in DuckDB instead of on every click. |
| **One mart per page** | Each sheet needs a single table, so no joins at query time. | No join cost. A flat table per page is fine because the marts are small; the star schema stays in the warehouse. |
| **Star schema where it matters** | Relationships to `dim_date` and `dim_channel` instead of a flat join. | Dimension attributes aren't repeated on every fact row, and Tableau only joins when a sheet needs both. |
| **Low column cardinality** | Dates are stored as DATE (not timestamps) wherever the time isn't needed; hours are 0-23 integers; feature values are short categories; `tags` and descriptions aren't exported. | Extracts compress by column. Fewer distinct values = smaller extract and faster filters. |
| **Hide unused fields** before publishing | Section 7, step 1. | Smaller extract, and less API data published. |
| **Extract, not live** | Tableau Public extract (Import mode). | Queries run against Tableau's in-memory column store, not the CSV. |
| **Parameters for the main filter** | The Channel parameter is a simple equality test in each source. | Cheap to evaluate, and it works the same on every source without cross-source filter blending. |
| **Measure it** | **Help → Settings and Performance → Start Performance Recording**, click through the pages, then **Stop**. | Shows which sheet or query is slow. Record the result here after the first build. |

## 11. Pre-publish checklist

- [ ] `build.py` ran today with all checks passing (Page 5 shows them).
- [ ] Every chart except the Page 1 tiles and Page 5 is filtered by **Is selected channel**.
- [ ] No totals, averages or rankings across channels. Page 1 tiles are alphabetical.
- [ ] No ratios, % change, share of total, scores or forecasts anywhere (including tooltips).
- [ ] Every page footer: "Source: YouTube Data API", the data date and the disclaimer.
- [ ] No logos or artwork.
- [ ] Colors, number formats and labels follow [dashboard_ux_style_guide.md](dashboard_ux_style_guide.md) (run its review checklist).
- [ ] Unused fields hidden. "Allow download" turned off after publishing.
- [ ] Calendar reminder set 2 days before `refresh_or_remove_by`.
