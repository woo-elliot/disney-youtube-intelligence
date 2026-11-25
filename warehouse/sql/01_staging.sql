-- =============================================================================
-- 01_staging.sql: typed, cleaned copies of the raw daily snapshots
-- =============================================================================
-- Inputs (registered by warehouse/build.py before this file runs):
--   raw_videos       every data/raw/YYYY-MM-DD/videos.parquet, unioned by column name
--   raw_channels     every data/raw/YYYY-MM-DD/channels.parquet
--   config_channels  config/channels.yaml (brand, handle, channel_id, ...)
--
-- Staging does types and parsing only: no business rules and no deduplication.
-- Duplicates are left in on purpose, so validate.py can detect them instead of
-- hiding them.
--
-- Timestamps: the API returns ISO 8601 strings in UTC ("2026-11-20T17:00:00Z").
-- They are stored as plain TIMESTAMP values that are always UTC (column suffix _utc),
-- because Tableau handles naive timestamps more predictably than time-zone-aware ones.
-- =============================================================================

CREATE OR REPLACE TABLE stg_videos AS
WITH parsed AS (
    SELECT
        CAST(snapshot_date AS DATE)                                       AS snapshot_date,
        CAST(CAST(snapshot_ts_utc AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS TIMESTAMP) AS snapshot_ts_utc,
        video_id,
        channel_id,
        TRIM(title)                                                       AS title,
        CAST(CAST(published_at AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS TIMESTAMP)    AS published_at_utc,
        duration_iso,
        -- ISO 8601 duration, e.g. PT1H2M3S, PT45S, P1DT2H (rare), P0D (upcoming/live).
        -- Days sit before the "T"; hours/minutes/seconds after it, so "M" is
        -- always minutes here (months never appear in video durations).
        COALESCE(TRY_CAST(regexp_extract(duration_iso, 'P(\d+)D', 1) AS INTEGER), 0)        AS dur_d,
        regexp_extract(duration_iso, 'T(.*)$', 1)                                            AS time_part,
        definition,
        caption,
        category_id,
        tags,
        default_audio_language,
        live_broadcast_content,
        has_shorts_hashtag,
        CAST(embed_width  AS INTEGER) AS embed_width,   -- pandas writes nullable ints as floats
        CAST(embed_height AS INTEGER) AS embed_height,
        CAST(view_count    AS BIGINT) AS view_count,
        CAST(like_count    AS BIGINT) AS like_count,     -- NULL when the channel hides likes
        CAST(comment_count AS BIGINT) AS comment_count,  -- NULL when comments are off
        is_pinned_top,
        in_lookback
    FROM raw_videos
)
SELECT
    * EXCLUDE (dur_d, time_part),
    dur_d * 86400
      + COALESCE(TRY_CAST(regexp_extract(time_part, '(\d+)H', 1) AS INTEGER), 0) * 3600
      + COALESCE(TRY_CAST(regexp_extract(time_part, '(\d+)M', 1) AS INTEGER), 0) * 60
      + COALESCE(TRY_CAST(regexp_extract(time_part, '(\d+)S', 1) AS INTEGER), 0)        AS duration_sec
FROM parsed;


CREATE OR REPLACE TABLE stg_channels AS
SELECT
    CAST(snapshot_date AS DATE)                                                  AS snapshot_date,
    CAST(CAST(snapshot_ts_utc AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS TIMESTAMP)  AS snapshot_ts_utc,
    channel_id,
    brand,
    title,
    custom_url,
    country,
    CAST(CAST(channel_published_at AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS TIMESTAMP) AS channel_created_at_utc,
    uploads_playlist_id,
    -- YouTube rounds public subscriber counts to 3 significant figures
    -- (e.g. 6,820,000), so small daily changes often show as 0.
    CAST(subscriber_count AS BIGINT) AS subscriber_count,
    hidden_subscriber_count,
    CAST(view_count  AS BIGINT) AS view_count,
    CAST(video_count AS BIGINT) AS video_count
FROM raw_channels;
