# Dashboard UX style guide

**Status:** team standard, v1.0 (2026-11-25) · **Applies to:** every dashboard built on this project's data, starting with the Tableau Public workbook ([tableau_build_guide.md](tableau_build_guide.md)).

**Why a standard:** a viewer moving between pages (or between dashboards from different analysts) should never have to re-learn where the filters are, what a color means, or whether "1.2M" is lifetime or daily. Each rule below has a reason; change a rule by updating this file, not one dashboard.

**Contents:** [Principles](#1-principles) · [Layout](#2-layout) · [Color](#3-color) · [Typography](#4-typography) · [Number and date formatting](#5-number-and-date-formatting) · [KPI tiles](#6-kpi-tiles) · [Chart types](#7-chart-types) · [Filters and interaction](#8-filters-and-interaction) · [Naming](#9-naming) · [Accessibility](#10-accessibility) · [Compliance (API policy)](#11-compliance-api-policy) · [Review checklist](#12-review-checklist)

---

## 1. Principles

1. **One question per page.** The page title is the question's subject; each chart answers part of it.
2. **Most important at the top left.** People read in an F-pattern: KPIs first, then trend, then detail.
3. **Show the number, then the context.** Every number says what it counts and over what period ("Views gained, last day"), never just "Views".
4. **Honest by default.** Caveats (rounded subscribers, heuristic Shorts, small samples) sit next to the chart they affect, not in a separate notes page.
5. **Consistency beats novelty.** The same metric uses the same name, format and color everywhere.

## 2. Layout

- **Canvas:** fixed 1200 × 800 px. Outer padding 24 px; 16 px between objects.
- **Zones, top to bottom:**

  | Zone | Height | Contents |
  |---|---|---|
  | Header | 64 px | Page title (left) · Channel selector · page filters · "Data as of" (right) · page navigation |
  | KPI row | 96 px | 2-5 KPI tiles, equal width |
  | Main | flexible | Primary chart left (about 60%), secondary chart right; detail or table below |
  | Notes | 1-2 lines | Caveats for the charts above, secondary text |
  | Footer | 40 px | Source line + disclaimer (section 11), identical on every page |

- Use layout containers (horizontal/vertical), not floating objects, so spacing stays even when content changes.
- Background: page `#f9f9f9`; chart cards `#ffffff` with a 1 px `#e7e7e7` border and no shadow.

## 3. Color

> **Dec 2026 restyle** (`tableau/restyle.py`): slot 1 is now `#2F6BFF` (was `#257de0`) and slot 2 is coral `#FF5A36`
> (was `#f47230`), with matching ramps; the page is cream `#FAF6EE`, cards are white with a 1 px `#1B1B1F` outline, and
> titles use Georgia. Slots keep their meaning. Re-run the palette validator before changing these again.

Colors come from the **validated reference palette** of the data-viz method this project uses. Its categorical order was tested for colorblind safety (worst adjacent-pair difference under simulated color-vision deficiency ΔE 11.8, target ≥ 8; normal-vision ΔE 20.5, floor ≥ 15). The palettes are installed in Tableau from `docs/tableau/Preferences.tps`. **If you change a hex value or the order, re-run the palette validator before using it.**

### 3.1 Categorical (identity): "DYI Categorical"

Assign slots **in this order**, and give each entity a fixed slot so it keeps its color on every page and filter state. Never cycle through the palette or color by rank.

| Slot | Hex | Assigned to |
|---|---|---|
| 1 | `#257de0` blue | Long-form · New release (0-30 days) · Trailer · cloud run · the selected channel/video |
| 2 | `#f47230` orange | Short · All-time top 50 · Teaser · local run |
| 3 | `#00b894` aqua | Other recent (31-365 days) · Clip |
| 4 | `#f2a600` yellow | Featurette |
| 5 | `#ee7fac` magenta | Behind the Scenes |
| 6 | `#008a17` green | Short (as a content type) |
| 7 | `#6a4ce2` violet | (spare) |
| 8 | `#ec4647` red | (spare) |
| Neutral | `#b4b4b4` gray | "Other", "Untracked older catalog", non-selected items |

- **Max series:** up to 8 in bars, lines or stacks. In charts where every color can sit next to every other (scatter, small multiples), use at most 3, and fold the rest into gray "Other".
- Slots 2-5 are below 3:1 contrast on white, so marks in those colors always have a direct label or a table view nearby.

### 3.2 Sequential (magnitude): "DYI Sequential Blue"

One hue, light to dark: `#cce3fd` → `#0e3d7e`. Use it for heat maps (Page 3 day × hour). Light = fewer, dark = more. Never use a rainbow or a red-green scale.

### 3.3 Status (state): "DYI Status"

Reserved for data-health states only. Never used for a data series.

| State | Hex | Always shown with |
|---|---|---|
| Pass / good | `#0aac23` | ✓ and the word "Pass" |
| Warn | `#fbb315` | ! and the word "Warn" |
| Fail | `#dc3c3d` | ✕ and the word "Fail" |

### 3.4 Ink and chrome

| Role | Hex |
|---|---|
| Primary text (titles, values) | `#191919` |
| Secondary text (axis labels, subtitles, notes, footer) | `#666666` |
| Gridlines | `#e7e7e7`, horizontal only, hairline |
| Axis / baseline | `#c2c2c2` |

Text is always an ink color, never a series color. The colored mark next to a label shows identity.

## 4. Typography

Use Tableau's built-in fonts, which render the same on Tableau Public for every viewer: **Tableau Book** for body text and **Tableau Semibold** for titles and values.

| Element | Size | Weight | Color |
|---|---|---|---|
| Page title | 20 pt | Semibold | Primary |
| Chart title | 12 pt | Semibold | Primary |
| Chart subtitle / caveat | 9 pt | Book | Secondary |
| KPI value | 24 pt | Semibold | Primary |
| KPI label | 9 pt | Book | Secondary |
| Axis labels, tooltips, table text | 9 pt | Book | Secondary / primary |
| Footer | 8 pt | Book | Secondary |

Sentence case everywhere ("Daily views gained", not "Daily Views Gained"). No all-caps titles.

## 5. Number and date formatting

| What | Format | Example |
|---|---|---|
| Counts in tiles and labels | Abbreviated, max 3 significant digits | `1.23M`, `48.2K`, `912` |
| Counts in tooltips and tables | Full number with thousands separators | `1,234,567` |
| Increases (`*_gained`) | Leading + for positive, − for negative | `+12.4K`, `−310` |
| Averages | Same abbreviation as counts; label it "Avg" | `Avg 52.1K` |
| Sample size | Always next to an average | `n = 14` |
| Dates | `Nov 25, 2026` in text; `Nov 25` on axes | |
| Times | 24-hour with zone, always | `14:00 UTC`, `09:00 PT` |
| Duration | `m:ss` under an hour | `2:31` |

- Never show percentages of YouTube data (no ratios; section 11). Percentages are fine only for pipeline metadata on Page 5.
- Axis starts at zero for bars. Lines may start above zero, with the axis labeled.
- Abbreviation in Tableau: **Default Properties → Number Format → Number (Custom)** → Display Units: Thousands (K) / Millions (M), 1 decimal.

## 6. KPI tiles

- **Anatomy (top to bottom):** label (what + period) → value → context line (as-of date, or "covers N days" when a gap exists).
- 2-5 tiles per row, equal width, same order on every page where they repeat.
- One number per tile. No sparkline unless there are at least 7 data points.
- A tile shows one channel's number. Never a portfolio total.
- No colored "good/bad" arrows on YouTube metrics: there's no target to judge against, and green/red would suggest one.
- Example: **Views gained, last day** · **+1.42M** · *Nov 25, 2026 · covers 1 day*

## 7. Chart types

| Question | Use | Don't use |
|---|---|---|
| Change over time | Line (2 px; markers only if < 15 points) or bars for daily increases | Area charts with overlapping series |
| Compare items in one channel | Horizontal bars, sorted by value, top N (≤ 15) | Pie or donut charts, 3-D |
| Parts of a daily whole | Stacked bars with ≤ 4 segments + gray "Other" | 100% stacked (that's a share, i.e. a ratio) |
| Two categorical dimensions (day × hour) | Heat map, sequential blue, with n in the tooltip | Bubble charts |
| Exact values | Table | Charts with a number on every mark |
| Status | Table with icon + label | Traffic-light circles alone |
| Single headline number | KPI tile | A one-bar chart |

- **One y-axis per chart.** Never use dual axes with different scales: make two charts.
- Direct-label at most the top 3 marks or the line ends. Everything else goes in the tooltip.
- Remove chart borders, vertical gridlines and redundant axis titles (e.g. "Brand" over brand names).
- Small samples: hide or gray out groups with fewer than 3 videos and say so in the subtitle.

## 8. Filters and interaction

- **All filters live in the header, in this order:** Channel · time window (if any) · page-specific filters. Never inside the chart area.
- **Channel** is a single-select parameter with no "All" option (section 11). It defaults to **Disney** and is shown on every page except Data health.
- Dropdowns for long lists; single-value lists (radio buttons) for 2-3 options (e.g. Moving window).
- Filter labels say what they filter: "Content type", not "content_type".
- **Tooltips** on every mark: title line (item name) → metric values with full numbers → context (n, date, caveats). Turn off "Include command buttons".
- **Actions:** highlight (not filter) across charts on the same page, so context isn't lost; "Watch on YouTube" link as a menu action on any video mark.
- Every page with a chart of individual videos also has a table view (a sheet or a "Show table" toggle).

## 9. Naming

| Thing | Rule | Example |
|---|---|---|
| Dashboards (tabs) | `<n>. <Page name>` | `4. What's moving now` |
| Sheets | `P<n> · <what it shows>` | `P4 · Top movers` |
| Data sources | Plain-English table name | `Video movers` |
| Fields (rename in Tableau) | Sentence case, include the period or basis | `Views gained (last day)`, `Avg views at day 7`, `Subscribers (rounded)` |
| Calculated fields | Say what it returns; filters start with "Is" | `Is selected channel`, `Video link` |
| Parameters | The control's label | `Channel`, `Moving window` |

Use one name per metric everywhere. "Views gained" always means an increase between snapshots; "Views" alone always means lifetime total.

## 10. Accessibility

- **Contrast:** text ≥ 4.5:1 on its background (primary and secondary inks on white both pass); marks and lines ≥ 3:1, or direct labels/a table view when a palette slot is lighter (section 3.1).
- **Never color alone:** every colored series has a legend or direct label; status always has an icon and a word.
- **Colorblind-safe:** only the validated palettes in section 3. No red-green pairs carrying meaning.
- **Table view:** every chart's data is available as a table (Page 2 and 5 tables; elsewhere, Tableau's "View Data" is turned off for policy reasons, so add a table sheet when a chart has more than 3 series).
- **Text alternatives:** each dashboard's description (Tableau Public "Edit Details") summarizes what each page shows, for screen-reader users.
- **Size:** no text under 8 pt; clickable marks at least 8 px.
- **Plain language:** no unexplained acronyms. "PT" and "UTC" are spelled out once per page in the notes.

## 11. Compliance (API policy)

These rules are part of the standard, because breaking them breaks the YouTube API Developer Policies (details in the README [Data policy](../README.md#data-policy)).

| Rule | Design consequence |
|---|---|
| No cross-channel totals or rankings | Channel is single-select. The only all-channel view (Page 1 tiles) is alphabetical with each channel's own numbers. Never sort channels by a value. |
| No derived metrics | Only raw counts, increases and simple averages. No engagement rate, %, share, growth rate, score, index or forecast. |
| Cite YouTube | Footer on every page: "Source: YouTube Data API · Data as of <date> (UTC)". |
| Disclaimer | Footer on every page: "Independent portfolio project, not affiliated with, sponsored by, or endorsed by The Walt Disney Company or any of its brands." |
| 30-day storage | Published data is refreshed or taken down by `refresh_or_remove_by` (shown on Page 5). Workbook download is turned off. |
| No logos or artwork | Text only. No brand, Disney or YouTube logos, thumbnails or key art. |

## 12. Review checklist

A second person (or a fresh look the next day) runs this before every publish.

- [ ] Each page answers one question, stated in its title.
- [ ] Header, KPI row, footer in the standard positions on every page.
- [ ] Only DYI palettes; each entity has its section 3.1 color on every page.
- [ ] No dual axes, pies, 3-D or 100% stacks.
- [ ] Numbers follow section 5 (abbreviated in labels, full in tooltips, n next to averages).
- [ ] Every metric name includes its period or basis.
- [ ] Filters only in the header; Channel single-select, default Disney.
- [ ] Every chart has a legend or direct labels and a table view where needed.
- [ ] Every section 11 compliance rule passes.
