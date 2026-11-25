-- =============================================================================
-- 03_facts.sql: daily fact tables (one row per entity per snapshot day)
-- =============================================================================
-- The API only returns LIFETIME totals (total views so far). Daily activity comes
-- from the difference between consecutive snapshots, computed with LAG() over
-- each video's / channel's own history.
--
-- *_gained columns are simple increases between two YouTube-provided totals, the
-- kind of metric the YouTube API policy guide lists as acceptable ("increase in
-- views, subscribers"). No ratios or scores are computed (policy III.E.4.h).
--
-- Gaps: if a day is missing (e.g. a failed run), the next row's *_gained covers
-- several days. days_since_prev_snapshot says how many, so it is never mistaken
-- for one day.
-- Negative values: YouTube sometimes corrects counts downward (spam view removal).
-- They are kept as-is and flagged by validate.py, not silently zeroed.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- fact_video_daily: grain = (video_id, snapshot_date)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE fact_video_daily AS
WITH s AS (
    SELECT
        v.video_id,
        v.channel_id,
        v.snapshot_date,
        v.snapshot_ts_utc,
        v.view_count    AS views,
        v.like_count    AS likes,
        v.comment_count AS comments,
        v.is_pinned_top,
        LAG(v.snapshot_date) OVER w AS prev_snapshot_date,
        LAG(v.view_count)    OVER w AS prev_views,
        LAG(v.like_count)    OVER w AS prev_likes,
        LAG(v.comment_count) OVER w AS prev_comments
    FROM stg_videos v
    WINDOW w AS (PARTITION BY v.video_id ORDER BY v.snapshot_date)
)
SELECT
    s.video_id,
    s.channel_id,
    s.snapshot_date,
    s.snapshot_ts_utc,
    s.views,
    s.likes,
    s.comments,
    s.prev_snapshot_date,
    s.snapshot_date - s.prev_snapshot_date                          AS days_since_prev_snapshot,
    s.views    - s.prev_views                                       AS views_gained,
    s.likes    - s.prev_likes                                       AS likes_gained,
    s.comments - s.prev_comments                                    AS comments_gained,
    s.snapshot_date - d.published_date_utc                          AS days_since_publish,
    -- exact age in hours at the moment of the snapshot (used for day-N velocity)
    date_diff('minute', d.published_at_utc, s.snapshot_ts_utc) / 60.0 AS hours_since_publish,
    s.prev_snapshot_date IS NULL                                    AS is_first_snapshot,
    s.is_pinned_top,
    -- Why the video is tracked ON THIS DAY (first match wins). Used by the
    -- "What's moving now" page to split a channel's daily views.
    CASE
        WHEN s.snapshot_date - d.published_date_utc <= 30 THEN 'New release (0-30 days)'
        WHEN s.is_pinned_top                               THEN 'All-time top 50'
        ELSE                                                    'Other recent (31-365 days)'
    END                                                             AS segment
FROM s
JOIN dim_video d USING (video_id);


-- ---------------------------------------------------------------------------
-- fact_channel_daily: grain = (channel_id, snapshot_date)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE fact_channel_daily AS
WITH s AS (
    SELECT
        c.channel_id,
        c.snapshot_date,
        c.snapshot_ts_utc,
        c.subscriber_count AS subscribers,
        c.view_count       AS total_views,
        c.video_count,
        LAG(c.snapshot_date)    OVER w AS prev_snapshot_date,
        LAG(c.subscriber_count) OVER w AS prev_subscribers,
        LAG(c.view_count)       OVER w AS prev_total_views,
        LAG(c.video_count)      OVER w AS prev_video_count
    FROM stg_channels c
    WINDOW w AS (PARTITION BY c.channel_id ORDER BY c.snapshot_date)
)
SELECT
    channel_id,
    snapshot_date,
    snapshot_ts_utc,
    subscribers,
    total_views,
    video_count,
    prev_snapshot_date,
    snapshot_date - prev_snapshot_date      AS days_since_prev_snapshot,
    subscribers - prev_subscribers          AS subscribers_gained,   -- coarse: counts are rounded by YouTube
    total_views - prev_total_views          AS total_views_gained,
    video_count - prev_video_count          AS videos_added,         -- net: uploads minus removals
    prev_snapshot_date IS NULL              AS is_first_snapshot
FROM s;
