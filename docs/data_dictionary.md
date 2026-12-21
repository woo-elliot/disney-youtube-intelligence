# Data dictionary

Every table in `data/warehouse.duckdb`, with column type, definition, source and caveats.
The warehouse is rebuilt from scratch by `python warehouse/build.py`. For how the layers fit together, see [warehouse.md](warehouse.md).

**Conventions**
- `_utc` timestamps are UTC. `_pt` timestamps are Pacific time (America/Los_Angeles), the studios' local time.
- `*_gained` = the increase between two consecutive snapshots of a YouTube-provided total. This is the kind of metric YouTube's API policy guide lists as acceptable. No ratios or scores are computed anywhere ([Data policy](../README.md#data-policy)).
- **Source** codes: **API** = straight from the YouTube Data API v3 (method in brackets); **Derived** = computed in this project's SQL; **Config** = `config/channels.yaml`.
- Retention: every row comes from snapshots less than 30 days old. A snapshot dated D is deleted on D + 30 by `ingest/retention.py`, which runs in both `snapshot.py` and `build.py`; `validate.py` fails the build if anything older remains.

**Tables at a glance**

| Layer | Table | Grain (one row per…) | Built in |
|---|---|---|---|
| Raw | `raw_videos`, `raw_channels` | video or channel per snapshot (views over Parquet files) | `build.py` |
| Staging | `stg_videos` | video per snapshot day | `01_staging.sql` |
| Staging | `stg_channels` | channel per snapshot day | `01_staging.sql` |
| Dimension | `dim_channel` | channel | `02_dims.sql` |
| Dimension | `dim_video` | video | `02_dims.sql` |
| Dimension | `dim_date` | calendar day | `02_dims.sql` |
| Fact | `fact_video_daily` | video per snapshot day | `03_facts.sql` |
| Fact | `fact_channel_daily` | channel per snapshot day | `03_facts.sql` |
| Mart | `mart_brand_daily` | channel per snapshot day | `04_marts.sql` |
| Mart | `mart_video_first_n_days` | video (with early-day data) | `04_marts.sql` |
| Mart | `mart_format_performance` | channel × format | `04_marts.sql` |
| Mart | `mart_title_features` | channel × format × feature × value | `04_marts.sql` |
| Mart | `mart_publish_timing` | channel × format × weekday × hour (PT) | `04_marts.sql` |
| Mart | `mart_video_movers` | video (in the latest snapshot) | `04_marts.sql` |
| Mart | `mart_channel_views_split` | channel × snapshot day × segment | `04_marts.sql` |
| Meta | `config_channels`, `meta_build`, `meta_validation`, `meta_snapshot_inventory`, `meta_runs` | config row / build / check / snapshot day / pipeline run | `build.py`, `validate.py` |

---

## Staging

### `stg_videos`
Typed copy of every daily video snapshot. No business rules and no deduplication (duplicates are left for `validate.py` to catch).

| Column | Type | Definition | Source | Caveats |
|---|---|---|---|---|
| snapshot_date | DATE | UTC calendar date of the snapshot run | Derived | Part of the grain key |
| snapshot_ts_utc | TIMESTAMP | Exact time the snapshot run started | Derived | Cloud runs are scheduled from 07:17 UTC but can start hours late |
| video_id | VARCHAR | YouTube video ID | API (videos.list `id`) | Grain key |
| channel_id | VARCHAR | Owning channel | API (`snippet.channelId`) | |
| title | VARCHAR | Video title, trimmed | API (`snippet.title`) | Can be edited after publishing |
| published_at_utc | TIMESTAMP | Publish time | API (`snippet.publishedAt`) | For premieres, the scheduled time |
| duration_iso | VARCHAR | Raw ISO 8601 duration, e.g. `PT2M31S` | API (`contentDetails.duration`) | `P0D` for upcoming or live videos |
| duration_sec | INTEGER | Duration in seconds | Derived from duration_iso | 0 for upcoming or live |
| definition | VARCHAR | `hd` or `sd` | API (`contentDetails.definition`) | |
| caption | VARCHAR | `true` if captions exist | API (`contentDetails.caption`) | String, not boolean (as returned) |
| category_id | VARCHAR | YouTube category ID (e.g. 1 = Film & Animation) | API (`snippet.categoryId`) | |
| tags | VARCHAR | Creator tags joined with `\|` | API (`snippet.tags`) | NULL when no tags |
| default_audio_language | VARCHAR | e.g. `en` | API | Often NULL |
| live_broadcast_content | VARCHAR | `none`, `upcoming` or `live` | API | |
| has_shorts_hashtag | BOOLEAN | `#shorts` in title or description | Derived at ingest | Descriptions themselves aren't stored (size) |
| embed_width, embed_height | INTEGER | Embed player size at `maxHeight=640` | API (videos.list `part=player`) | Follows aspect ratio: 360×640 = vertical. NULL for upcoming videos |
| view_count | BIGINT | Lifetime views at snapshot time | API (`statistics.viewCount`) | |
| like_count | BIGINT | Lifetime likes | API (`statistics.likeCount`) | NULL if the channel hides likes |
| comment_count | BIGINT | Lifetime comments | API (`statistics.commentCount`) | NULL if comments are off |
| is_pinned_top | BOOLEAN | Video is in its channel's all-time top 50 list | Derived (snapshot.py) | Top-50 list re-picked weekly |
| in_lookback | BOOLEAN | Published within the lookback window (default 365 days) | Derived (snapshot.py) | |

### `stg_channels`

| Column | Type | Definition | Source | Caveats |
|---|---|---|---|---|
| snapshot_date | DATE | UTC date of the snapshot | Derived | Grain key |
| snapshot_ts_utc | TIMESTAMP | Run start time | Derived | |
| channel_id | VARCHAR | YouTube channel ID | API (channels.list `id`) | Grain key |
| brand | VARCHAR | Brand label | Config | |
| title | VARCHAR | Channel name | API (`snippet.title`) | |
| custom_url | VARCHAR | Handle, e.g. `@pixar` | API (`snippet.customUrl`) | |
| country | VARCHAR | Channel country | API (`snippet.country`) | NULL when not set (e.g. @disney) |
| channel_created_at_utc | TIMESTAMP | Channel creation time | API (`snippet.publishedAt`) | |
| uploads_playlist_id | VARCHAR | Playlist holding all uploads | API (`contentDetails.relatedPlaylists.uploads`) | |
| subscriber_count | BIGINT | Subscribers | API (`statistics.subscriberCount`) | **Rounded by YouTube to 3 significant figures**, so daily changes are coarse |
| hidden_subscriber_count | BOOLEAN | Owner hid the count | API | |
| view_count | BIGINT | Lifetime channel views | API (`statistics.viewCount`) | |
| video_count | BIGINT | Public videos on the channel | API (`statistics.videoCount`) | |

---

## Dimensions

### `dim_channel`
One row per configured channel. Descriptive fields come from the latest snapshot.

| Column | Type | Definition | Source |
|---|---|---|---|
| channel_id | VARCHAR | Primary key | Config (verified via API `forHandle`) |
| brand | VARCHAR | Brand label used across the dashboard | Config |
| handle | VARCHAR | Handle the ID was resolved from | Config |
| title | VARCHAR | Channel name (latest) | API |
| country | VARCHAR | Channel country (latest) | API |
| created_at_utc | TIMESTAMP | Channel creation time | API |
| uploads_playlist_id | VARCHAR | Uploads playlist | Config |
| first_snapshot_date, last_snapshot_date | DATE | First and last day the channel appears in the data | Derived |

### `dim_video`
One row per video ever seen. Attributes come from the video's latest snapshot.

| Column | Type | Definition | Source / rule |
|---|---|---|---|
| video_id | VARCHAR | Primary key | API |
| channel_id | VARCHAR | Foreign key → dim_channel | API |
| title | VARCHAR | Latest title | API |
| published_at_utc / published_date_utc | TIMESTAMP / DATE | Publish time and date (UTC) | API |
| published_at_pt | TIMESTAMP | Publish time in Pacific time | Derived |
| publish_day_of_week_pt / _num_pt | VARCHAR / BIGINT | Weekday name; number with 1 = Monday | Derived (PT) |
| publish_hour_pt | BIGINT | Hour 0–23, Pacific | Derived |
| duration_sec | INTEGER | Length in seconds | Derived |
| is_vertical | BOOLEAN | Embed width < height | Derived from API player size |
| shape_known | BOOLEAN | Player size was available | Derived |
| is_short_heuristic | BOOLEAN | Best guess that the video is a YouTube Short | **Heuristic**, see below |
| format | VARCHAR | `Short` or `Long-form` (from is_short_heuristic) | Derived |
| content_type | VARCHAR | Trailer / Teaser / Clip / Featurette / Behind the Scenes / Short / Other | **Rule-based**, see below |
| title_length / title_length_bucket | BIGINT / VARCHAR | Characters; `<30`, `30-49`, `50-69`, `70+` | Derived |
| title_has_trailer / _official / _teaser | BOOLEAN | Whole word in title (case-insensitive) | Derived |
| title_has_number | BOOLEAN | Title contains a digit | Derived |
| title_all_caps_words | BIGINT | Count of words with 2+ capital letters only (e.g. "LEGO") | Derived |
| has_shorts_hashtag, tags, category_id, definition, caption, default_audio_language, live_broadcast_content | | As in stg_videos | API |
| is_pinned_top_latest / in_lookback_latest | BOOLEAN | Tracking flags on the latest snapshot | Derived |
| first_snapshot_date / last_snapshot_date | DATE | First and last day observed | Derived |
| published_during_tracking | BOOLEAN | Published on or after (tracking start − 1 day), so its early days were observed | Derived |

**Shorts heuristic (`is_short_heuristic`).** The API has no official Shorts flag. Rules apply in order:
1. Upcoming or live, or duration 0 → not a Short.
2. Longer than 180 s → not a Short (YouTube's maximum Short length is 3 minutes).
3. Player shape known → Short if **vertical** or `#shorts` is in the title or description.
4. Shape unknown → Short if `#shorts`, or duration ≤ 60 s.

*Why not the brief's "≤ 180 s" rule:* on 2026-11-25 it flagged 80% of videos as Shorts, including 557 of 570 trailers (trailers are usually 1–3 minutes and widescreen). In a sample test, the vertical-player signal agreed with every `#shorts` video and with widescreen trailers.
*Limitation:* a vertical video posted as a regular upload counts as a Short, and a 16:9 Short counts as long-form.

**Content type (`content_type`).** Based on the title; the first matching rule wins:

| Order | Type | Title contains (case-insensitive) |
|---|---|---|
| 1 | Behind the Scenes | "behind the scenes", "behind-the-scenes", "BTS", "making of" |
| 2 | Featurette | "featurette", "special look", "first look" |
| 3 | Teaser | "teaser" (so "Teaser Trailer" → Teaser) |
| 4 | Trailer | "trailer" |
| 5 | Clip | "clip", "sneak peek", "scene" |
| 6 | Short | no match above, and is_short_heuristic |
| 7 | Other | everything else |

*Limitation:* rules depend on studio title conventions. "Other" is large (about a third of videos) and includes compilations, music, interviews and promos.

### `dim_date`
One row per day from the oldest publish date to the latest snapshot. Columns: `date_key` (DATE, primary key), `year`, `quarter`, `month`, `month_name`, `iso_week`, `day_of_week`, `day_of_week_num` (1 = Monday), `is_weekend`, `has_snapshot` (a snapshot exists for that day).

---

## Facts

### `fact_video_daily`
Grain: (video_id, snapshot_date). This is the time series of each tracked video.

| Column | Type | Definition | Caveats |
|---|---|---|---|
| video_id, channel_id | VARCHAR | Keys → dim_video, dim_channel | |
| snapshot_date / snapshot_ts_utc | DATE / TIMESTAMP | When observed | |
| views / likes / comments | BIGINT | Lifetime totals at snapshot time | Likes and comments can be NULL (hidden or off) |
| prev_snapshot_date | DATE | Previous day this video was observed | NULL on its first snapshot |
| days_since_prev_snapshot | BIGINT | Days between the two snapshots | > 1 means the *_gained columns cover a gap. For a new release, counted from the channel's previous snapshot |
| hours_since_prev_snapshot | DOUBLE | Real hours between the two snapshots | Cloud runs are roughly 21-35 hours apart, not exactly 24 |
| views_gained / likes_gained / comments_gained | BIGINT | Increase since the previous snapshot | For a video published after the channel's previous snapshot, the first total counts in full (it started from 0). NULL on the first snapshot of any other video. **Can be negative** when YouTube removes spam views (flagged by validate.py, kept as-is) |
| days_since_publish | BIGINT | snapshot_date − published_date_utc | Calendar days |
| hours_since_publish | DOUBLE | Exact age at snapshot time | Used for day-N velocity |
| is_first_snapshot | BOOLEAN | First time this video was observed | |
| is_pinned_top | BOOLEAN | In its channel's all-time top 50 list on that day | From stg_videos |
| segment | VARCHAR | Why the video is tracked on that day, first match wins: `New release (0-30 days)` (published ≤ 30 days before the snapshot), `All-time top 50`, `Other recent (31-365 days)` | Derived. A video moves from New release to another segment as it ages |

### `fact_channel_daily`
Grain: (channel_id, snapshot_date).

| Column | Type | Definition | Caveats |
|---|---|---|---|
| channel_id | VARCHAR | Key → dim_channel | |
| snapshot_date / snapshot_ts_utc | DATE / TIMESTAMP | When observed | |
| subscribers / total_views / video_count | BIGINT | Channel totals | Subscribers rounded by YouTube |
| prev_snapshot_date / days_since_prev_snapshot | DATE / BIGINT | As in fact_video_daily | |
| subscribers_gained | BIGINT | Change in the (rounded) subscriber count | Often 0, and moves in steps (e.g. 10,000) |
| total_views_gained | BIGINT | Change in lifetime channel views | Covers ALL videos, not only tracked ones |
| videos_added | BIGINT | Net change in public video count | Uploads minus removals or privated videos |
| is_first_snapshot | BOOLEAN | | |

---

## Marts (dashboard tables)

Rules for all marts:
- Every mart is at channel grain or finer. No cross-channel totals or rankings (API policy).
- `sum_views`/`n_videos` and `sum_views_day_7`/`n_with_day_7` sit next to the averages, so Tableau can re-aggregate correctly: `SUM(sum_views) / SUM(n_videos)`.
- **Medians cannot be re-aggregated.** Use them only at the mart's own grain.
- The **comparable set** used by the format, title and timing marts is videos published 7–365 days before the latest snapshot, excluding upcoming and live videos. Lifetime views depend strongly on age, so `avg_views_day_7` (age-controlled) is the fairer comparison once enough day-7 values exist (check `n_with_day_7`).

### `mart_brand_daily`
Grain: (channel_id, snapshot_date). Powers the Portfolio overview page.
Columns: `channel_id`, `brand`, `snapshot_date`, `subscribers`, `subscribers_gained`, `total_views`, `total_views_gained`, `video_count`, `videos_added`, `days_since_prev_snapshot` (as in fact_channel_daily), plus:
- `tracked_videos` (BIGINT): videos this project tracks for that channel that day (last 12 months + top 50).
- `tracked_views_gained` (BIGINT): sum of `views_gained` over those videos. It is lower than `total_views_gained`, because the channel's older catalog keeps earning views too.

### `mart_video_first_n_days`
Grain: video_id (only videos with at least one observed day-N value). Powers the Release performance page.

| Column | Type | Definition |
|---|---|---|
| video_id, channel_id, brand, title, content_type, format, published_at_utc, published_date_utc | | From dim_video and dim_channel |
| views_day_1 / 3 / 7 / 14 / 28 | BIGINT | Views at the **first snapshot taken at least N×24 h after publish**, if one was taken within N×24 + 30 h; otherwise NULL |
| age_hours_day_7 | DOUBLE | Exact age when the day-7 value was taken (168–198 h) |
| latest_views / latest_days_since_publish | BIGINT | Most recent observation |
| rank_day_7_in_channel | BIGINT | Rank by views_day_7 **within the channel only**. NULL if no day-7 value |

*Caveats:* snapshots are daily, so "day 7" means 7 to about 8 days after publish (exact value in age_hours_day_7). Videos published before tracking began only have the later day-N values that fell inside the tracking window. The 30-day retention limit means day-28 values exist only for videos published in about the first two days of the window.

### `mart_format_performance`
Grain: (channel_id, format). Powers the Format & timing page.
Columns: `channel_id`, `brand`, `format`, `n_videos`, `sum_views`, `avg_views`, `median_views` (lifetime views at the latest snapshot), `n_with_day_7`, `sum_views_day_7`, `avg_views_day_7`, `avg_duration_sec`.

### `mart_title_features`
Grain: (channel_id, format, feature, feature_value). Long layout: one row per feature value.
`feature` is one of: `Title length` (values `<30`, `30-49`, `50-69`, `70+`), `Has "Trailer"`, `Has "Official"`, `Has "Teaser"`, `Has a number`, `Has an ALL-CAPS word` (values `Yes` or `No`).
Columns: `channel_id`, `brand`, `format`, `feature`, `feature_value`, `n_videos`, `sum_views`, `avg_views`, `median_views`, `n_with_day_7`, `sum_views_day_7`, `avg_views_day_7`.
*Caveat:* these are associations, not causes. For example, "Trailer" titles may do well because trailers accompany big releases.

### `mart_publish_timing`
Grain: (channel_id, format, publish_day_of_week_pt, publish_hour_pt).
Columns: `channel_id`, `brand`, `format`, `publish_day_of_week_pt`, `publish_day_of_week_num_pt` (for sorting), `publish_hour_pt`, `n_videos`, `sum_views`, `avg_views`, `median_views`, `n_with_day_7`, `sum_views_day_7`, `avg_views_day_7`.
*Caveat:* many day × hour cells hold only 1–2 videos, so filter to `n_videos >= 3` before drawing conclusions.

### `mart_video_movers`
Grain: video_id, for every video in the latest snapshot. Powers the What's moving now page.

| Column | Type | Definition |
|---|---|---|
| video_id, channel_id, brand, title, content_type, format, published_date_utc | | From dim_video and dim_channel |
| as_of_date | DATE | The latest snapshot date (the day these numbers describe) |
| segment | VARCHAR | As in fact_video_daily, on the latest day |
| days_since_publish, latest_views | BIGINT | On the latest day |
| views_gained_last_day | BIGINT | views_gained on the latest snapshot. Includes the first views of new releases |
| last_day_span_days | BIGINT | Days that increase covers (> 1 after a missed run) |
| views_gained_7d | BIGINT | Sum of views_gained over snapshots in the last 7 days |
| days_covered_7d | BIGINT | Days those increases actually cover, rounded from real hours (fewer than 7 early in tracking) |
| avg_daily_views_7d | DOUBLE | views_gained_7d divided by the real elapsed time in days (hours / 24): a simple average of daily increases ("average daily views", acceptable under the policy guide) |
| rank_last_day_in_channel, rank_7d_in_channel | BIGINT | Rank by the two increases **within the channel only**. NULL when the increase is NULL |

### `mart_channel_views_split`
Grain: (channel_id, snapshot_date, segment). Where a channel's daily views come from. Powers the What's moving now page.
Columns: `channel_id`, `brand`, `snapshot_date`, `days_since_prev_snapshot`, `segment`, `segment_order` (1–4, for sorting), `n_videos` (NULL for the untracked row), `views_gained`.
- The three tracked segments are sums of `views_gained` from fact_video_daily.
- `Untracked older catalog` = the channel's `total_views_gained` minus all tracked videos: views earned by videos older than 12 months that aren't in the top 50.
- *Caveat:* YouTube updates channel totals and video counts at slightly different times, so the untracked row can be off, or even negative, on single days. `validate.py` warns when it's negative. Read it across several days.
- Empty until there are two snapshot days (increases need a previous day).

---

## Meta

| Table | Contents |
|---|---|
Pipeline metadata, not YouTube data. Powers the Data health page.

| Table | Contents |
|---|---|
| `config_channels` | `config/channels.yaml` loaded as a table: brand, handle, group, status, channel_id, uploads_playlist_id |
| `meta_build` | One row per build: `built_at_utc`, `snapshot_days`, `first_snapshot`, `last_snapshot`, `refresh_or_remove_by` (first_snapshot + 30: the date any published copy must be refreshed or taken down), `sql_files` |
| `meta_validation` | One row per check from the latest build: `checked_at_utc`, `check`, `status` (PASS / WARN / FAIL), `detail` |
| `meta_snapshot_inventory` | One row per stored snapshot day: `snapshot_date`, `snapshot_ts_utc`, `channels`, `videos`, `delete_on` (snapshot_date + 30, the rule in `ingest/retention.py`) |
| `meta_runs` | One row per snapshot run, from `run_log.csv` (`source` = local) and `ci_run_log.csv` (`source` = cloud): `run_ts_utc`, `snapshot_date`, `mode`, `lookback_days`, `channels_processed`, `videos_requested`, `videos_returned`, `api_calls`, `quota_units_est`, `purged_days`, `error_count`, `errors`, `ci_run_id`, `daily_quota_limit` (10,000, the default Data API quota) |

## Files outside the warehouse

| File | Contents | In git? |
|---|---|---|
| `data/raw/YYYY-MM-DD/videos.parquet`, `channels.parquet` | Raw daily snapshots (columns as in stg_*, untyped) | No (30-day API data) |
| `data/raw/pinned_top_videos.csv` | channel_id, video_id, view_count_at_pin, pinned_date | No |
| `data/raw/run_log.csv` | One row per local snapshot run: time, mode, channels, videos, API calls, quota units, purged days, errors | No |
| `data/raw/ci_run_log.csv` | Same columns plus `ci_run_id`, for cloud runs | No |
| `data/validation_report.md` | Latest validation results | No (regenerated) |
| `exports/*.csv`, `exports/_manifest.csv` | Dashboard tables for Tableau, written by `warehouse/export.py` only when validation passes; the manifest lists rows, build time and `refresh_or_remove_by` | No (API data) |
| `config/channels.yaml` | Brand, handle and verified IDs only | Yes |
