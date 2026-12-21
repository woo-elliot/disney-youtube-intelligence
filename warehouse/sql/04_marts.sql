-- =============================================================================
-- 04_marts.sql: small, pre-aggregated tables for the dashboard
-- =============================================================================
-- Why marts: the dashboard reads a few hundred to few thousand rows instead of
-- scanning the full fact table, so it stays fast, and every metric is defined once
-- in SQL instead of re-derived in Tableau calculated fields.
--
-- API-policy rules applied to every mart (see README "Data policy"):
--   * Every mart is at channel grain or finer. There are no cross-channel totals or
--     rankings. Rankings exist only WITHIN one channel.
--   * Only raw counts, increases and simple averages/medians of them. No ratios
--     (e.g. no engagement rate) and no scores.
--   * sum_views/n_videos and sum_views_day_7/n_with_day_7 are included next to the
--     averages, so Tableau can re-aggregate correctly (SUM(sum_views) / SUM(n_videos)).
--     Medians cannot be re-aggregated: use them only at the grain they were built at.
--
-- "Comparable set" used by the format/title/timing marts:
--   videos published 7-365 days before the latest snapshot. Lifetime views depend
--   heavily on age, so very new videos (still climbing) and very old pinned hits are
--   excluded. avg_views_day_7 is the cleaner, age-controlled comparison and fills
--   in as daily snapshots accumulate.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- mart_brand_daily: per channel per day KPIs (grain: channel_id, snapshot_date)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE mart_brand_daily AS
SELECT
    f.channel_id,
    c.brand,
    f.snapshot_date,
    f.subscribers,
    f.subscribers_gained,
    f.total_views,
    f.total_views_gained,
    f.video_count,
    f.videos_added,
    f.days_since_prev_snapshot,
    v.tracked_videos,
    v.tracked_views_gained          -- views gained by the videos this project tracks (recent + top 50)
FROM fact_channel_daily f
JOIN dim_channel c USING (channel_id)
LEFT JOIN (
    SELECT channel_id, snapshot_date,
           COUNT(*)          AS tracked_videos,
           CAST(SUM(views_gained) AS BIGINT) AS tracked_views_gained
    FROM fact_video_daily
    GROUP BY ALL
) v USING (channel_id, snapshot_date);


-- ---------------------------------------------------------------------------
-- mart_video_first_n_days: early view counts per video (grain: video_id)
-- ---------------------------------------------------------------------------
-- views_day_N = views at the FIRST snapshot taken at least N x 24 hours after
-- publish, and no more than N x 24 + 30 hours after (so a missed day leaves a blank
-- instead of a misleadingly late number). Snapshots run daily, so the real age is
-- between N and about N + 1 days; age_hours_day_7 records it exactly.
-- Only videos with at least one observed day-N value are included.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE mart_video_first_n_days AS
WITH n AS (SELECT UNNEST([1, 3, 7, 14, 28]) AS n_days),
hit AS (
    SELECT
        f.video_id,
        n.n_days,
        arg_min(f.views, f.hours_since_publish)               AS views_at_n,
        MIN(f.hours_since_publish)                            AS age_hours_at_n
    FROM fact_video_daily f
    JOIN n ON f.hours_since_publish >= n.n_days * 24
          AND f.hours_since_publish <  n.n_days * 24 + 30
    GROUP BY ALL
),
wide AS (
    SELECT
        video_id,
        MAX(views_at_n)     FILTER (WHERE n_days = 1)  AS views_day_1,
        MAX(views_at_n)     FILTER (WHERE n_days = 3)  AS views_day_3,
        MAX(views_at_n)     FILTER (WHERE n_days = 7)  AS views_day_7,
        MAX(views_at_n)     FILTER (WHERE n_days = 14) AS views_day_14,
        MAX(views_at_n)     FILTER (WHERE n_days = 28) AS views_day_28,
        MAX(age_hours_at_n) FILTER (WHERE n_days = 7)  AS age_hours_day_7
    FROM hit
    GROUP BY video_id
),
latest AS (
    SELECT video_id, views AS latest_views, days_since_publish AS latest_days_since_publish
    FROM fact_video_daily
    QUALIFY ROW_NUMBER() OVER (PARTITION BY video_id ORDER BY snapshot_date DESC) = 1
)
SELECT
    d.video_id,
    d.channel_id,
    c.brand,
    d.title,
    d.content_type,
    d.format,
    d.published_at_utc,
    d.published_date_utc,
    w.views_day_1, w.views_day_3, w.views_day_7, w.views_day_14, w.views_day_28,
    w.age_hours_day_7,
    l.latest_views,
    l.latest_days_since_publish,
    -- Rank WITHIN the channel only (cross-channel rankings are not used, per API policy)
    CASE WHEN w.views_day_7 IS NOT NULL THEN
        RANK() OVER (PARTITION BY d.channel_id, (w.views_day_7 IS NOT NULL) ORDER BY w.views_day_7 DESC)
    END AS rank_day_7_in_channel
FROM wide w
JOIN dim_video d   USING (video_id)
JOIN dim_channel c USING (channel_id)
JOIN latest l      USING (video_id);


-- Comparable set shared by the next three marts (a temp view, not exported).
CREATE OR REPLACE TEMP VIEW comparable_videos AS
WITH latest_snapshot AS (SELECT MAX(snapshot_date) AS d FROM fact_video_daily),
latest AS (
    SELECT f.video_id, f.views
    FROM fact_video_daily f, latest_snapshot ls
    WHERE f.snapshot_date = ls.d
)
SELECT
    v.*,
    l.views AS latest_views,
    m.views_day_7
FROM dim_video v
JOIN latest l USING (video_id)
LEFT JOIN mart_video_first_n_days m USING (video_id)
CROSS JOIN latest_snapshot ls
WHERE v.published_date_utc BETWEEN ls.d - 365 AND ls.d - 7
  AND v.live_broadcast_content NOT IN ('upcoming', 'live');


-- ---------------------------------------------------------------------------
-- mart_format_performance: Shorts vs long-form (grain: channel_id, format)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE mart_format_performance AS
SELECT
    v.channel_id,
    c.brand,
    v.format,
    COUNT(*)                         AS n_videos,
    CAST(SUM(v.latest_views) AS BIGINT) AS sum_views,
    AVG(v.latest_views)              AS avg_views,
    MEDIAN(v.latest_views)           AS median_views,
    COUNT(v.views_day_7)             AS n_with_day_7,
    CAST(SUM(v.views_day_7) AS BIGINT) AS sum_views_day_7,
    AVG(v.views_day_7)               AS avg_views_day_7,
    AVG(v.duration_sec)              AS avg_duration_sec
FROM comparable_videos v
JOIN dim_channel c USING (channel_id)
GROUP BY ALL;


-- ---------------------------------------------------------------------------
-- mart_title_features: title traits vs views (grain: channel_id, format, feature, feature_value)
-- ---------------------------------------------------------------------------
-- Long ("tidy") layout: one row per feature value, so Tableau can show every feature
-- with a single chart and a feature filter. These are associations, not causes:
-- e.g. "Trailer" titles may do well because trailers are big releases.
CREATE OR REPLACE TABLE mart_title_features AS
WITH long AS (
    SELECT channel_id, format, latest_views, views_day_7, 'Title length'      AS feature, title_length_bucket AS feature_value FROM comparable_videos
    UNION ALL SELECT channel_id, format, latest_views, views_day_7, 'Has "Trailer"',     CASE WHEN title_has_trailer  THEN 'Yes' ELSE 'No' END FROM comparable_videos
    UNION ALL SELECT channel_id, format, latest_views, views_day_7, 'Has "Official"',    CASE WHEN title_has_official THEN 'Yes' ELSE 'No' END FROM comparable_videos
    UNION ALL SELECT channel_id, format, latest_views, views_day_7, 'Has "Teaser"',      CASE WHEN title_has_teaser   THEN 'Yes' ELSE 'No' END FROM comparable_videos
    UNION ALL SELECT channel_id, format, latest_views, views_day_7, 'Has a number',      CASE WHEN title_has_number   THEN 'Yes' ELSE 'No' END FROM comparable_videos
    UNION ALL SELECT channel_id, format, latest_views, views_day_7, 'Has an ALL-CAPS word', CASE WHEN title_all_caps_words > 0 THEN 'Yes' ELSE 'No' END FROM comparable_videos
)
SELECT
    l.channel_id,
    c.brand,
    l.format,
    l.feature,
    l.feature_value,
    COUNT(*)                 AS n_videos,
    CAST(SUM(l.latest_views) AS BIGINT) AS sum_views,
    AVG(l.latest_views)      AS avg_views,
    MEDIAN(l.latest_views)   AS median_views,
    COUNT(l.views_day_7)     AS n_with_day_7,
    CAST(SUM(l.views_day_7) AS BIGINT) AS sum_views_day_7,
    AVG(l.views_day_7)       AS avg_views_day_7
FROM long l
JOIN dim_channel c USING (channel_id)
GROUP BY ALL;


-- ---------------------------------------------------------------------------
-- mart_publish_timing: publish day/hour (Pacific) vs views
-- (grain: channel_id, format, publish_day_of_week_pt, publish_hour_pt)
-- ---------------------------------------------------------------------------
-- Fine grain on purpose so Tableau can build a day x hour heat map. Many cells hold
-- only 1-2 videos: filter on n_videos (e.g. >= 3) before reading anything into them.
CREATE OR REPLACE TABLE mart_publish_timing AS
SELECT
    v.channel_id,
    c.brand,
    v.format,
    v.publish_day_of_week_pt,
    v.publish_day_of_week_num_pt,
    v.publish_hour_pt,
    COUNT(*)                 AS n_videos,
    CAST(SUM(v.latest_views) AS BIGINT) AS sum_views,
    AVG(v.latest_views)      AS avg_views,
    MEDIAN(v.latest_views)   AS median_views,
    COUNT(v.views_day_7)     AS n_with_day_7,
    CAST(SUM(v.views_day_7) AS BIGINT) AS sum_views_day_7,
    AVG(v.views_day_7)       AS avg_views_day_7
FROM comparable_videos v
JOIN dim_channel c USING (channel_id)
GROUP BY ALL;


-- ---------------------------------------------------------------------------
-- mart_video_movers: which videos are gaining views right now (grain: video_id)
-- ---------------------------------------------------------------------------
-- Powers the "What's moving now" page. One row per video in the latest snapshot.
-- Window sums use views_gained, so a missed day is still counted once (its gain is
-- folded into the next row). hours_covered_7d is the real time between the snapshots
-- behind that sum (runs are 21-35 hours apart, not exactly 24); days_covered_7d is the
-- same span rounded to whole days. For a new release both start at the channel's last
-- snapshot before it was published.
-- avg_daily_views_7d is a simple average of daily increases, which the API policy
-- guide lists as acceptable ("average daily views"). Ranks are WITHIN one channel.
CREATE OR REPLACE TABLE mart_video_movers AS
WITH ls AS (SELECT MAX(snapshot_date) AS d FROM fact_video_daily),
w AS (
    SELECT
        f.video_id,
        MAX(f.views)                    FILTER (WHERE f.snapshot_date = ls.d)          AS latest_views,
        MAX(f.days_since_publish)       FILTER (WHERE f.snapshot_date = ls.d)          AS days_since_publish,
        ANY_VALUE(f.segment)            FILTER (WHERE f.snapshot_date = ls.d)          AS segment,
        MAX(f.views_gained)             FILTER (WHERE f.snapshot_date = ls.d)          AS views_gained_last_day,
        MAX(f.days_since_prev_snapshot) FILTER (WHERE f.snapshot_date = ls.d)          AS last_day_span_days,
        CAST(SUM(f.views_gained)        FILTER (WHERE f.snapshot_date > ls.d - 7) AS BIGINT) AS views_gained_7d,
        SUM(f.hours_since_prev_snapshot) FILTER (WHERE f.snapshot_date > ls.d - 7
                                                 AND f.views_gained IS NOT NULL)        AS hours_covered_7d,
        ANY_VALUE(ls.d)                                                                 AS as_of_date
    FROM fact_video_daily f, ls
    GROUP BY f.video_id
    HAVING COUNT(*) FILTER (WHERE f.snapshot_date = ls.d) > 0
)
SELECT
    w.video_id,
    d.channel_id,
    c.brand,
    d.title,
    d.content_type,
    d.format,
    d.published_date_utc,
    w.as_of_date,
    w.segment,
    w.days_since_publish,
    w.latest_views,
    w.views_gained_last_day,
    w.last_day_span_days,
    w.views_gained_7d,
    CAST(ROUND(w.hours_covered_7d / 24.0) AS BIGINT)                     AS days_covered_7d,
    w.views_gained_7d * 24.0 / NULLIF(w.hours_covered_7d, 0)            AS avg_daily_views_7d,
    CASE WHEN w.views_gained_last_day IS NOT NULL THEN
        RANK() OVER (PARTITION BY d.channel_id, (w.views_gained_last_day IS NOT NULL)
                     ORDER BY w.views_gained_last_day DESC) END          AS rank_last_day_in_channel,
    CASE WHEN w.views_gained_7d IS NOT NULL THEN
        RANK() OVER (PARTITION BY d.channel_id, (w.views_gained_7d IS NOT NULL)
                     ORDER BY w.views_gained_7d DESC) END                AS rank_7d_in_channel
FROM w
JOIN dim_video d   USING (video_id)
JOIN dim_channel c USING (channel_id);


-- ---------------------------------------------------------------------------
-- mart_channel_views_split: where each channel's daily views come from
-- (grain: channel_id, snapshot_date, segment)
-- ---------------------------------------------------------------------------
-- The three tracked segments are sums of video views_gained. "Untracked older
-- catalog" = the channel's total_views_gained minus all tracked videos, i.e. views
-- earned by videos this project doesn't track (older than 12 months and not top 50).
-- Caveat: YouTube updates channel totals and video counts on slightly different
-- schedules, so the untracked number can be off (even negative) on single days.
-- validate.py warns when that happens. Read it over several days, not one.
CREATE OR REPLACE TABLE mart_channel_views_split AS
WITH tracked AS (
    SELECT channel_id, snapshot_date, segment,
           COUNT(*)                          AS n_videos,
           CAST(SUM(views_gained) AS BIGINT) AS views_gained
    FROM fact_video_daily
    WHERE views_gained IS NOT NULL
    GROUP BY ALL
),
untracked AS (
    SELECT c.channel_id, c.snapshot_date, 'Untracked older catalog' AS segment,
           CAST(NULL AS BIGINT)                                  AS n_videos,
           c.total_views_gained - COALESCE(t.views_gained, 0)    AS views_gained
    FROM fact_channel_daily c
    LEFT JOIN (SELECT channel_id, snapshot_date, CAST(SUM(views_gained) AS BIGINT) AS views_gained
               FROM tracked GROUP BY ALL) t USING (channel_id, snapshot_date)
    WHERE c.total_views_gained IS NOT NULL
)
SELECT
    x.channel_id,
    ch.brand,
    x.snapshot_date,
    f.days_since_prev_snapshot,
    x.segment,
    CASE x.segment WHEN 'New release (0-30 days)'    THEN 1
                   WHEN 'All-time top 50'            THEN 2
                   WHEN 'Other recent (31-365 days)' THEN 3
                   ELSE 4 END                         AS segment_order,
    x.n_videos,
    x.views_gained
FROM (SELECT * FROM tracked UNION ALL SELECT * FROM untracked) x
JOIN dim_channel ch USING (channel_id)
JOIN fact_channel_daily f USING (channel_id, snapshot_date);
