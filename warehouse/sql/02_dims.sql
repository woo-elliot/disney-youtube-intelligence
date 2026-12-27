-- =============================================================================
-- 02_dims.sql: dimension tables (one row per channel / video / date)
-- =============================================================================
-- Descriptive attributes come from the LATEST snapshot a video or channel appears
-- in, because titles and tags can be edited after publishing.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- dim_channel: one row per tracked channel
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE dim_channel AS
WITH latest AS (
    SELECT *
    FROM stg_channels
    QUALIFY ROW_NUMBER() OVER (PARTITION BY channel_id ORDER BY snapshot_ts_utc DESC) = 1
),
seen AS (
    SELECT channel_id, MIN(snapshot_date) AS first_snapshot_date, MAX(snapshot_date) AS last_snapshot_date
    FROM stg_channels GROUP BY channel_id
)
SELECT
    cfg.channel_id,
    cfg.brand,
    cfg.handle,
    l.title,
    l.country,
    l.channel_created_at_utc            AS created_at_utc,
    cfg.uploads_playlist_id,
    s.first_snapshot_date,
    s.last_snapshot_date
FROM config_channels cfg
LEFT JOIN latest l USING (channel_id)
LEFT JOIN seen   s USING (channel_id);


-- ---------------------------------------------------------------------------
-- dim_video: one row per video ever seen in a snapshot
-- ---------------------------------------------------------------------------
-- format is the video's LENGTH GROUP, from the duration the API returns:
--   'Up to 3 min' : 180 s or less
--   'Over 3 min'  : longer than 180 s
--   'No length'   : upcoming or live, so the API has no duration yet
-- It is not a guess at the kind of video. YouTube's policy guide says not to "infer or
-- estimate the content category/type of a video", so this project no longer labels
-- videos as Shorts, trailers, teasers, clips and so on (it did until 2026-12-27).
-- The title_has_* columns only say whether a word is in the title.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE dim_video AS
WITH latest AS (
    SELECT *
    FROM stg_videos
    QUALIFY ROW_NUMBER() OVER (PARTITION BY video_id ORDER BY snapshot_ts_utc DESC) = 1
),
seen AS (
    SELECT video_id, MIN(snapshot_date) AS first_snapshot_date, MAX(snapshot_date) AS last_snapshot_date
    FROM stg_videos GROUP BY video_id
),
tracking AS (
    SELECT MIN(snapshot_date) AS tracking_start_date FROM stg_videos
),
base AS (
    SELECT
        l.*,
        s.first_snapshot_date,
        s.last_snapshot_date,
        t.tracking_start_date,
        lower(l.title) AS t,
        timezone('America/Los_Angeles', CAST(l.published_at_utc AS TIMESTAMP) AT TIME ZONE 'UTC') AS published_at_pt
    FROM latest l
    JOIN seen s USING (video_id)
    CROSS JOIN tracking t
)
SELECT
    video_id,
    channel_id,
    title,
    published_at_utc,
    CAST(published_at_utc AS DATE)               AS published_date_utc,
    published_at_pt,                             -- Pacific time (studio local time), for timing analysis
    dayname(published_at_pt)                     AS publish_day_of_week_pt,
    isodow(published_at_pt)                      AS publish_day_of_week_num_pt,   -- 1 = Monday
    hour(published_at_pt)                        AS publish_hour_pt,
    duration_sec,
    CASE WHEN live_broadcast_content IN ('upcoming', 'live') OR duration_sec = 0 THEN 'No length'
         WHEN duration_sec <= 180 THEN 'Up to 3 min'
         ELSE 'Over 3 min' END                   AS format,
    -- Title features (used by mart_title_features)
    length(title)                                AS title_length,
    CASE WHEN length(title) < 30 THEN '<30'
         WHEN length(title) < 50 THEN '30-49'
         WHEN length(title) < 70 THEN '50-69'
         ELSE '70+' END                          AS title_length_bucket,
    regexp_matches(t, '\btrailer\b')             AS title_has_trailer,
    regexp_matches(t, '\bofficial\b')            AS title_has_official,
    regexp_matches(t, '\bteaser\b')              AS title_has_teaser,
    regexp_matches(title, '\d')                  AS title_has_number,
    len(regexp_extract_all(title, '\b[A-Z]{2,}\b')) AS title_all_caps_words,  -- words of 2+ capital letters
    tags,
    category_id,
    definition,
    caption,
    default_audio_language,
    live_broadcast_content,
    is_pinned_top                                AS is_pinned_top_latest,
    in_lookback                                  AS in_lookback_latest,
    first_snapshot_date,
    last_snapshot_date,
    -- TRUE when the video was published after tracking began, so its early days
    -- were observed. FALSE = only lifetime totals from mid-life onward are known.
    (CAST(published_at_utc AS DATE) >= tracking_start_date - 1) AS published_during_tracking
FROM base;


-- ---------------------------------------------------------------------------
-- dim_date: one row per calendar day from the oldest publish date to the latest snapshot
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE dim_date AS
WITH bounds AS (
    SELECT
        LEAST((SELECT MIN(published_date_utc) FROM dim_video), (SELECT MIN(snapshot_date) FROM stg_videos)) AS d0,
        (SELECT MAX(snapshot_date) FROM stg_videos) AS d1
),
days AS (
    SELECT CAST(UNNEST(generate_series(d0, d1, INTERVAL 1 DAY)) AS DATE) AS date_key FROM bounds
)
SELECT
    date_key,
    year(date_key)                           AS year,
    quarter(date_key)                        AS quarter,
    month(date_key)                          AS month,
    monthname(date_key)                      AS month_name,
    weekofyear(date_key)                     AS iso_week,
    dayname(date_key)                        AS day_of_week,
    isodow(date_key)                         AS day_of_week_num,   -- 1 = Monday
    isodow(date_key) IN (6, 7)               AS is_weekend,
    date_key IN (SELECT DISTINCT snapshot_date FROM stg_videos) AS has_snapshot
FROM days;
