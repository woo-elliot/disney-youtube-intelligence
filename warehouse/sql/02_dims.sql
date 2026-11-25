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
-- Shorts detection (is_short_heuristic). The API has NO official "is Short" flag.
-- Rules, applied in order:
--   1. Upcoming/live, or duration 0          -> not a Short
--   2. Longer than 180 s                     -> not a Short (Shorts max length is 3 min)
--   3. Player shape known (embed_width/height from videos.list part=player):
--        vertical (width < height) OR "#shorts" in title/description -> Short
--   4. Shape unknown (older snapshots):  "#shorts" OR duration <= 60 s -> Short
-- Why not the brief's "duration <= 180 s" rule: on 2026-11-25 it flagged 80% of
-- videos, including 557 of 570 trailers (trailers are typically 1-3 min, widescreen).
--
-- content_type: rule-based from the TITLE, first match wins (order matters:
-- "Teaser Trailer" -> Teaser, "Behind the scenes of the trailer" -> Behind the Scenes):
--   Behind the Scenes : "behind the scenes", "behind-the-scenes", "BTS", "making of"
--   Featurette        : "featurette", "special look", "first look"
--   Teaser            : "teaser"
--   Trailer           : "trailer"
--   Clip              : "clip", "sneak peek", "scene"
--   Short             : no title match AND is_short_heuristic
--   Other             : everything else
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
        (l.embed_width IS NOT NULL AND l.embed_height IS NOT NULL) AS shape_known,
        (l.embed_width < l.embed_height)                           AS is_vertical,
        timezone('America/Los_Angeles', CAST(l.published_at_utc AS TIMESTAMP) AT TIME ZONE 'UTC') AS published_at_pt
    FROM latest l
    JOIN seen s USING (video_id)
    CROSS JOIN tracking t
),
flags AS (
    SELECT
        *,
        CASE
            WHEN live_broadcast_content IN ('upcoming', 'live') OR duration_sec = 0 THEN FALSE
            WHEN duration_sec > 180 THEN FALSE
            WHEN shape_known THEN is_vertical OR has_shorts_hashtag
            ELSE has_shorts_hashtag OR duration_sec <= 60
        END AS is_short_heuristic
    FROM base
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
    is_vertical,
    shape_known,
    is_short_heuristic,
    CASE WHEN is_short_heuristic THEN 'Short' ELSE 'Long-form' END AS format,
    CASE
        WHEN regexp_matches(t, 'behind[ -]the[ -]scenes|\bbts\b|making of') THEN 'Behind the Scenes'
        WHEN regexp_matches(t, 'featurette|special look|first look')       THEN 'Featurette'
        WHEN regexp_matches(t, '\bteaser\b')                                THEN 'Teaser'
        WHEN regexp_matches(t, '\btrailer\b')                               THEN 'Trailer'
        WHEN regexp_matches(t, '\bclip\b|sneak peek|\bscene\b')             THEN 'Clip'
        WHEN is_short_heuristic                                             THEN 'Short'
        ELSE 'Other'
    END                                          AS content_type,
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
    has_shorts_hashtag,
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
FROM flags;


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
