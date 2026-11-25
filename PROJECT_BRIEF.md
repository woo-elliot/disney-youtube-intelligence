# Project Brief: Disney Brand YouTube Intelligence

> **For Claude Code:** This file is the full brief for the project. Read it top to bottom before writing any code. Work through the phases in order, and stop at the end of each phase so I can review it. Ask me before making any decision not covered here.

---

## 1. Context: why this project exists

I'm **Elliot Woo**, a senior at Purdue in Business Analytics & Information Management (BAIM), graduating May 2027. I've been a Business Analyst Intern at The Middleby Corporation since June 2025.

I'm targeting Disney's **Analyst, BI Engineering** role (Job ID 10164766, Burbank, CA) on the **Enterprise Research & Analytics / Brand Analytics** team. The role covers YouTube data and BI: data pipelines, YouTube API and CMS data, data models, dashboards, governance, UX standards, LLM-powered analytics and executive storytelling.

The role asks for 3+ years of experience, which I don't have. This project is meant to **show I understand the job by doing a small version of it** on public data, so I can:
- share it with a contact at Disney Burbank and with people on the analytics team
- use it in applications for Disney's Associate Data Analyst roles, the junior version of this job, which reopen often
- talk about it in interviews

**Constraint:** I don't have a YouTube channel with real traffic. Almost everything uses **public data from Disney's own brand channels** through the YouTube Data API v3.

**Positioning:** This is an **independent project using public data**. It must not imply any affiliation with or endorsement by Disney. Add that disclaimer to the README and the dashboard. Don't use Disney logos or trademarked artwork; text brand names are fine.

---

## 2. How the project maps to the job posting

Every component exists to prove a specific line from the posting. Keep this mapping in the README.

| Job requirement (paraphrased) | What proves it in this project |
|---|---|
| Extract and manage data from YouTube's API and reporting systems | `ingest/` pipeline using the YouTube Data API v3 (+ optional Analytics API demo) |
| Know YouTube-specific dimensions, metrics and reporting schemas | Data dictionary + `docs/youtube_schema_notes.md` (Data API vs. Analytics API vs. CMS/Reporting API) |
| Combine disparate sources with SQL into coherent outputs | DuckDB star schema + SQL marts |
| Data integration, warehousing, migration | Raw → staging → marts layering, with daily snapshots building a time series |
| Data governance, documentation, validation and QA | `docs/data_dictionary.md`, automated validation checks, quota/run logging |
| BI dashboards, with performance optimization and UX standardization | Power BI dashboard (built by me) + `docs/dashboard_ux_style_guide.md` + aggregated marts for performance |
| Platform-native APIs for TikTok, IG, FB, Threads, X | `docs/cross_platform_api_notes.md` + a small hand-collected sample |
| LLM-powered analytics, prompt engineering, agentic workflows | Comment theme/sentiment classifier + natural-language-to-SQL agent |
| Preferred: AI-assisted dev tools (Claude Code, Cursor, Copilot) | This project is built with Claude Code; say so in the README |
| Executive-level data storytelling | `deliverables/executive_memo.md`: 3 findings, 3 recommendations |

---

## 3. Tech stack

- **Python 3.11+**
- **YouTube Data API v3** (API key, no OAuth needed for public data)
- **DuckDB** as the local warehouse (a single file, easy to share)
- **SQL** for all modeling (plain `.sql` files run by a small Python runner; dbt is optional, so ask me before adding it)
- **Anthropic API (Claude)** for the LLM layer
- **GitHub Actions** for the daily scheduled snapshot (my laptop won't be awake every day)
- **Power BI Desktop** for the dashboard. **I build this by hand.** Claude Code prepares clean CSV/Parquet exports and a step-by-step build guide.
- Secrets in `.env` locally (git-ignored) and GitHub Actions secrets in CI. **Never commit API keys.**

---

## 4. Repo structure (target)

```
disney-youtube-intelligence/
├── README.md
├── PROJECT_BRIEF.md            # this file
├── .env.example                # YOUTUBE_API_KEY=, ANTHROPIC_API_KEY=
├── .gitignore
├── requirements.txt
├── config/
│   └── channels.yaml           # brand → handle → resolved channel_id
├── ingest/
│   ├── youtube_client.py       # API wrapper w/ quota tracking + retries
│   ├── resolve_channels.py     # handles → channel IDs (run once)
│   ├── snapshot.py             # daily run: channels + videos stats
│   └── comments.py             # pulls top comments for selected videos
├── warehouse/
│   ├── build.py                # runs SQL files in order
│   ├── sql/
│   │   ├── 01_staging.sql
│   │   ├── 02_dims.sql
│   │   ├── 03_facts.sql
│   │   └── 04_marts.sql
│   └── validate.py             # data quality checks
├── llm/
│   ├── classify_comments.py    # theme + sentiment classification
│   ├── prompts/                # versioned prompt files
│   └── ask.py                  # natural-language → SQL agent (CLI)
├── exports/                    # CSV/Parquet for Power BI
├── data/
│   ├── raw/                    # daily JSON/Parquet snapshots (committed by CI)
│   └── warehouse.duckdb        # git-ignored; rebuilt from raw
├── docs/
│   ├── data_dictionary.md
│   ├── youtube_schema_notes.md
│   ├── cross_platform_api_notes.md
│   ├── dashboard_ux_style_guide.md
│   └── powerbi_build_guide.md
├── deliverables/
│   └── executive_memo.md
└── .github/workflows/
    └── daily_snapshot.yml
```

---

## 5. Phases

### Phase 0: Setup
- Create the repo structure, `requirements.txt`, `.gitignore`, `.env.example` and README skeleton.
- Walk me through getting a **YouTube Data API v3 key** (Google Cloud Console → new project → enable "YouTube Data API v3" → create an API key → restrict it to that API).
- **Stop here** and wait for me to add the key.

### Phase 1: Channel config
Target brands (from the brands the job posting names). **Handles must be verified.** Use `channels.list` with the `forHandle` parameter to resolve and confirm each one, and flag any that don't resolve. Don't guess channel IDs.

Starting list (verify each):
- Disney (`@disney`)
- Marvel Entertainment (`@marvel`)
- Pixar (`@pixar`)
- Star Wars (`@starwars`)
- Disney+ (`@disneyplus`)
- Hulu (`@hulu`)
- Walt Disney Animation Studios (`@disneyanimation`)
- 20th Century Studios (`@20thcenturystudios`)
- Disney Parks (`@disneyparks`)
- National Geographic (`@natgeo`)

Optional benchmark (non-Disney) channels, about 3, for comparison: e.g., Warner Bros., Universal Pictures, Netflix. Ask me before adding them.

Save the resolved IDs and uploads playlist IDs to `config/channels.yaml`.

### Phase 2: Ingestion pipeline
**Quota rules (important):** The default quota is 10,000 units/day. `channels.list`, `playlistItems.list`, `videos.list` and `commentThreads.list` each cost about **1 unit** per call. `search.list` costs about **100 units**, so **don't use `search.list`**. Get videos through each channel's **uploads playlist** (`contentDetails.relatedPlaylists.uploads`).

`snapshot.py` (daily):
1. For each channel: `channels.list` (snippet, statistics, contentDetails), and save the channel-level stats.
2. Page through the uploads playlist to collect video IDs. To control volume, keep **videos published in the last 12 months**, plus the channel's all-time top 50 by views on the first run. Make the lookback configurable.
3. Call `videos.list` in **batches of 50 IDs** (snippet, statistics, contentDetails) and save the stats.
4. Write raw output to `data/raw/YYYY-MM-DD/` as Parquet (or newline-delimited JSON) with a `snapshot_date` column.
5. Log the run: timestamp, channels processed, videos processed, estimated quota used, errors. Write it to `data/raw/run_log.csv`.
6. Make it idempotent: re-running the same day overwrites that day's snapshot rather than duplicating it.
7. Add retries with backoff, and fail loudly when the key is missing or invalid.

`comments.py`:
- For a selected set of videos (e.g., the top 30 trailers or most-viewed recent videos), pull up to ~200 top-level comments each using `commentThreads.list` with `order=relevance`.
- Store comment ID, video ID, text, like count and published date. **Don't store commenter names or channel IDs**, since the analysis doesn't need personal info.

`daily_snapshot.yml` (GitHub Actions):
- Cron once a day, running `snapshot.py`, then committing the new `data/raw/` files back to the repo.
- Store `YOUTUBE_API_KEY` as a repo secret.
- **Priority:** Phase 2 should run as early as possible. Daily snapshots must build up for 3–4 weeks before the velocity analysis works.

### Phase 3: Warehouse (DuckDB + SQL)
Layers:
- **staging:** cleaned and typed versions of raw data. Parse ISO 8601 durations to seconds and normalize timestamps to UTC.
- **dims:**
  - `dim_channel` (channel_id, brand, handle, title, country, created_at)
  - `dim_video` (video_id, channel_id, title, published_at, duration_sec, is_short_heuristic, content_type, tags, category_id)
  - `dim_date`
- **facts:**
  - `fact_video_daily` (video_id, snapshot_date, views, likes, comments, plus **daily deltas** computed with window functions)
  - `fact_channel_daily` (channel_id, snapshot_date, subscribers, total_views, video_count, plus deltas)
  - `fact_comment` (comment_id, video_id, published_at, like_count, text, sentiment, theme), with LLM fields filled in Phase 5
- **marts (pre-aggregated for dashboard performance):**
  - `mart_brand_daily`: portfolio KPIs by brand per day
  - `mart_video_first_n_days`: views at day 1/3/7/14/28 after publish (where snapshots allow)
  - `mart_format_performance`: Shorts vs. long-form, by brand
  - `mart_title_features`: title length, has "Trailer"/"Official"/"Teaser", numbers, all-caps words vs. performance
  - `mart_publish_timing`: day-of-week / hour-of-day vs. performance

Notes:
- **Shorts detection:** the API has no official "is Short" flag. Use a heuristic (duration ≤ 180s, or "#shorts" in title/description), name the column `is_short_heuristic`, and document the limitation.
- **content_type:** rule-based classification from titles (Trailer, Teaser, Clip, Featurette, Behind the Scenes, Short, Other). Document the rules.
- For videos published before tracking began, only lifetime totals are known, not early-day velocity. Handle and document this.

`validate.py`: checks that run after every build and print a pass/fail report:
- no duplicate (video_id, snapshot_date)
- no negative daily deltas, or flag them (YouTube sometimes corrects counts downward)
- every video maps to a known channel
- snapshot freshness (latest snapshot ≤ 1 day old)
- row counts don't change by more than X% day over day (anomaly flag)

### Phase 4: Exports + Power BI guide
- Export the marts and dims to `exports/` as CSV or Parquet.
- Write `docs/powerbi_build_guide.md`: step-by-step instructions for me to build the dashboard in Power BI Desktop, covering import, relationships (star schema), suggested DAX measures (e.g., 7-day views, engagement rate = (likes + comments) / views, WoW growth), and the page layout below.
- Dashboard pages:
  1. **Portfolio overview:** KPI tiles by brand, subscriber and view trends
  2. **Release performance:** first-7-day views for recent trailers, ranked
  3. **Format & timing:** Shorts vs. long-form, publish day/hour
  4. **Audience voice:** comment themes and sentiment by brand/title (after Phase 5)
- Include a **performance optimization** section: why the model imports pre-aggregated marts instead of the raw fact, star schema vs. flat tables, reducing column cardinality, Import vs. DirectQuery.
- Write `docs/dashboard_ux_style_guide.md`: color palette, KPI tile rules, number formatting, chart-type rules, filter placement, naming conventions, accessibility (contrast, colorblind-safe). Write it as a team standard, because that's what the job asks for.

### Phase 5: LLM layer
`classify_comments.py`:
- Use the Anthropic API to classify each comment with **sentiment** (positive / neutral / negative / mixed) and **theme** (from a fixed taxonomy, e.g., excitement/hype, casting/characters, story/plot, nostalgia, visual effects/animation, criticism of studio/franchise, request/wishlist, release/availability, music, other).
- Batch comments (e.g., 25–50 per request) and return **structured JSON**. Validate the output against a schema and retry on bad JSON.
- Store prompts in `llm/prompts/` with version names (e.g., `classify_v1.md`). Log which prompt version produced which labels.
- **Evaluation:** I hand-label ~100 comments, then report the model's agreement with my labels. Include this in the README, because it shows real prompt engineering rather than "I called an API."
- Cache results so comments are never re-classified (cost control).

`ask.py` (agentic NL-to-SQL):
- CLI: `python llm/ask.py "Which Marvel trailers in the last 90 days had the highest first-7-day views?"`
- The agent gets the schema from the data dictionary, writes **read-only** SQL against DuckDB, runs it, and on an error reads the error and fixes the query (max 3 attempts). It then returns the answer plus the SQL it used.
- Guardrails: SELECT only, row limit, timeout.
- Include 10 example questions and their outputs in `docs/`.

### Phase 6: Documentation + deliverables
- `docs/data_dictionary.md`: every table and column, with type, definition, source and caveats.
- `docs/youtube_schema_notes.md`: explain the difference between:
  - **Data API v3:** public metadata and stats (what this project uses)
  - **YouTube Analytics API:** owner-only, OAuth-based, with dimensions like `trafficSourceType`, `ageGroup`, `deviceType`, and metrics like `estimatedMinutesWatched`, `averageViewDuration`, `subscribersGained`
  - **YouTube Reporting API / CMS content-owner reports:** bulk reports for content owners like Disney
  - How this project's model would extend if it had Analytics/CMS access, e.g., adding `fact_video_traffic_source_daily`.
  - **Optional:** I may create a tiny personal channel and connect the Analytics API via OAuth to demo real owner-only dimensions. The view counts don't matter. Build this as a separate optional script (`ingest/analytics_api_demo.py`) only if I ask.
- `docs/cross_platform_api_notes.md`: a short comparison of TikTok, Instagram, Facebook, Threads and X native analytics APIs. Cover what's available for owned vs. public accounts, the auth model, and the key metrics, and how a cross-platform model would unify them (a `fact_post_daily` with a `platform` column). **Research current docs and don't rely on memory**, because these APIs change often. Include a small hand-collected sample (CSV, ~20 posts for 2–3 brands) that I provide, and show it joined into the model.
- `deliverables/executive_memo.md`: a one-page memo to a hypothetical VP of Digital Marketing with **3 findings, 3 recommendations**, each backed by a number from the data. Plain language, no jargon. Write the draft after the data has accumulated, and I'll edit it.
- `README.md`: what this is, the disclaimer, the requirement-mapping table (section 2), an architecture diagram (Mermaid), how to run it, dashboard screenshots (I'll add them), LLM eval results, and limitations.

---

## 6. Definition of done
- [ ] Daily snapshots running automatically in GitHub Actions for 3+ weeks
- [ ] Warehouse rebuilds from raw with one command; validation report passes
- [ ] Power BI dashboard (4 pages) built and screenshotted
- [ ] Comment classifier with documented eval against ~100 hand labels
- [ ] NL-to-SQL agent working on 10 example questions
- [ ] Data dictionary, schema notes, cross-platform notes, UX style guide complete
- [ ] Executive memo with 3 data-backed findings and recommendations
- [ ] README with disclaimer and requirement mapping
- [ ] 2–3 minute Loom walkthrough recorded (me)

## 7. Working rules for Claude Code
- Stop after each phase for my review.
- Keep code simple and readable. I'll be explaining it in interviews.
- Comment the "why", not just the "what".
- Never commit secrets. Never use `search.list`. Track API quota.
- Don't collect personal data about commenters.
- When something about an external API is uncertain, check the current official docs rather than guessing.
- Ask before adding new dependencies or frameworks.

## 8. Timeline (target)
- **This week:** Phases 0–2 (get the daily snapshots running ASAP)
- **Weeks 2–3:** Phases 3–4
- **Winter break:** Phases 5–6, the memo, the Loom, then outreach
