# Disney Brand YouTube Intelligence

A small, end-to-end version of a brand analytics BI stack built on **public YouTube data** from Disney's brand channels: an API ingestion pipeline, a DuckDB star schema, data validation, an LLM natural-language-to-SQL agent, and a Tableau dashboard, all built to follow YouTube's API policies (see [Data policy](#data-policy)).

> **Disclaimer:** This is an independent portfolio project using publicly available data from the YouTube Data API v3. It is not affiliated with, sponsored by, or endorsed by The Walt Disney Company or any of its brands. Brand names are used only to identify public channels. No logos or trademarked artwork are used.

**Try it:** [Ask the data, live](#live-demo) (plain-English questions → SQL) · [Tableau dashboard](#dashboard)

## Live demo

**Ask the data:** [ask-disney-youtube.streamlit.app](https://ask-disney-youtube.streamlit.app). Pick an example question (free) or type your own; Claude writes
read-only SQL against today's warehouse and shows the query. Live questions are rate-limited and budget-capped.
The app sleeps when nobody is using it, so the first visit can take about a minute to wake up.

**What's hot right now** (free, no AI, `app/topics.py`): *Trending topics* ranks the phrases in one channel's video titles
(franchises, shows, characters such as "Avengers: Doomsday" or "Ahsoka") by the views those videos gained in the last day or
7 days. *Search a topic* finds every tracked video whose title mentions a word, channel by channel. Following the project's
data rule, topics are ranked only within a channel, and the search lists channels A-Z without ranking or adding them together.
How it's hosted, and how it stays inside the 30-day data rule: [app/README.md](app/README.md).

## Status

| Phase | What | Status |
|---|---|---|
| 0 | Repo setup, API key | Done |
| 1 | Channel config (verified handles → channel IDs) | Done: 10/10 resolved |
| 2 | Daily ingestion + GitHub Actions schedule | Done: daily since 2026-11-25, from 07:17 UTC with backup runs |
| 3 | DuckDB warehouse (staging → dims/facts → marts) + validation | Done: 13 checks on every build |
| 4 | Exports + Tableau dashboard + UX style guide | Done: five pages, live on Tableau Public |
| 5 | LLM layer (NL-to-SQL agent + eval) | Done: 30/30 on the first graded run, live in the app |
| 6 | Docs | Done |

## Architecture

Daily API snapshots → 30-day raw Parquet → DuckDB star schema (staging → dimensions → facts → marts) → validation → Tableau.
Full diagram, layer design and validation checks: [docs/warehouse.md](docs/warehouse.md). Every table and column: [docs/data_dictionary.md](docs/data_dictionary.md).

## How to run

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then paste your YOUTUBE_API_KEY
python ingest/resolve_channels.py   # once: verify handles -> config/channels.yaml (10 units)
python ingest/snapshot.py           # daily: ~220 units (weekly top-50 re-pick ~1,900). Normally runs in GitHub Actions
python warehouse/build.py --pull    # download cloud snapshots, rebuild, validate (13 checks), export CSVs for Tableau
python llm/ask.py "How many subscribers does Pixar have as of the latest snapshot?"   # needs ANTHROPIC_API_KEY
```

Then build the dashboard with [docs/tableau_build_guide.md](docs/tableau_build_guide.md).

**Refreshing the data on a Mac:** double-click `Refresh Dashboard.command` (or drag it to your Dock). It runs the `build.py --pull` step above, then opens the dashboard, or tells you to press F5 if Tableau is already open. If a validation check fails, `exports/` is not rewritten, so the dashboard keeps the last good data.

## Decisions that differ from the brief

- **Dashboard tool: Tableau Public instead of Power BI Desktop.** Power BI Desktop is Windows-only, and the project is built on a Mac. Tableau Public is free, runs natively on macOS, and publishes a shareable link. The data is public, so a public workbook is fine. Power BI concepts (star schema, measures, Import vs. DirectQuery) are still covered in the build guide, mapped to their Tableau equivalents (relationships, calculated fields, extracts vs. live).

- **No YouTube comment collection or sentiment analysis, and no non-Disney comparison channels.** Both were in the original brief and were dropped for API-policy reasons (below).

- **Dashboard page 4 is "What's moving now" instead of "Audience voice", plus a 5th "Data health" page.** Audience voice needed comment sentiment. The brief's engagement-rate and week-over-week-growth measures aren't built either (derived metrics).

## Data policy

This project follows the [YouTube API Services Developer Policies](https://developers.google.com/youtube/terms/developer-policies) and the [policy guide](https://developers.google.com/youtube/terms/developer-policies-guide) strictly. Wherever a rule was ambiguous, the stricter reading was used. Each rule below is enforced in code or design.

| Rule (policy section) | How this project complies |
|---|---|
| Public API data, statistics included, may be stored for at most 30 days (III.E.4.b, d) | `ingest/retention.py` deletes a snapshot dated D on day D + 30. It runs in `snapshot.py` and again in `build.py`, so snapshots downloaded from the cloud are deleted on the laptop too. `exports/` is rewritten from the warehouse on every build. GitHub Actions stores snapshots as artifacts with `retention-days: 30`. No YouTube data belongs in git, because git history is permanent. Tableau had saved preview pictures with numbers inside the starter workbook; they were removed from the file and its history on 2026-12-27, and a test now blocks them. `config/channels.yaml` holds identifiers only. The 3–4 week analysis window fits inside the limit. |
| No new or derived metrics without YouTube's approval (III.E.4.h) | Only metrics the policy guide lists as acceptable: raw counts, increases (e.g. views gained since publish, subscribers gained), and simple averages (e.g. average daily views). No engagement rates, ratios or scores. |
| No ranking or tracking views between different channels (policy guide); combining data only across channels of the same content owner (III.E.2.a) | Only Disney-owned channels are tracked. Each channel's metrics are shown on their own, with no cross-channel totals or leaderboards. Rankings exist only within a single channel. |
| Comment text is API data under the same limits; no derived data from it | Comments are not collected. (An early version pulled comments for a planned sentiment classifier. That was removed and the data deleted.) |
| Show that YouTube is the source (III.F.2.a) | Every dashboard page cites "Source: YouTube Data API". |
| Published copies count as storage too | The Tableau Public workbook is built from the newest 21 days only (`build.py --last-days 21`), so a fresh copy stays inside the limit for more than a week. It is refreshed weekly, or taken down by the `refresh_or_remove_by` date that every build prints. Workbook download is turned off. The README links to the live dashboard instead of committing screenshots of the numbers to git. |
| No guessing a video's type (policy guide) | Videos are grouped only by the duration the API returns. Title charts only check whether a word is in the title. |
| Terms and privacy policy (III.A) | The app asks visitors to accept its terms and privacy policy first, and links both policies in the footer. Visitors' questions are not saved. |
| Never expose API credentials (III.D.4) | Key in a git-ignored `.env` locally and an encrypted Actions secret in CI. |

## Dashboard

Five pages, each one channel at a time: **1. Portfolio overview**, **2. Release performance**, **3. Format & timing**, **4. What's moving now** (which videos are gaining views, and new releases vs. top hits vs. older catalog), **5. Data health** (validation checks, freshness, quota use and the 30-day deletion timeline).

- Build steps: [docs/tableau_build_guide.md](docs/tableau_build_guide.md) · Design standard: [docs/dashboard_ux_style_guide.md](docs/dashboard_ux_style_guide.md)
- Live: [Tableau Public](https://public.tableau.com/app/profile/elliot.woo6630/viz/DisneyBrandYoutubeIntelligence/1_Portfoliooverview)
- Look (Dec 2026): cream page, outlined white cards, Georgia titles. Applied to the saved workbook by `tableau/restyle.py`.

## LLM evaluation

`llm/ask.py` turns a plain-English question into one read-only SQL query with Claude Opus 5.5. **Claude sees only the schema, never the data:** after a test query it gets the row count and column names, and the result table prints locally. Guardrails are enforced in code: SELECT only, 16 allowlisted tables, a read-only connection with file access off, a 1,000-row cap, a 10 s timeout, and at most 3 SQL attempts per question. Design, guardrails and the UAT plan: [docs/llm_agent.md](docs/llm_agent.md).

The eval set (`llm/eval/questions.yaml`) has 30 graded cases: 20 answerable questions graded by execution accuracy against hand-written gold SQL, and 10 that must be declined (cross-channel rankings, derived metrics, data the API doesn't provide, a delete request).

**First run (2026-11-28, prompt `ask_v1`, Claude Opus 5.5, effort medium): 30/30 passed, $0.39 total.** Six questions were reworded on 2026-12-27 to ask about video length instead of type, and the updated set hasn't been graded yet. In the first run, all 20 answers matched the gold results (1.05 SQL attempts per question, no failed queries) and all 10 out-of-bounds questions were declined with the reason and an allowed alternative. A perfect score on this set means the set is too easy, so harder cases (ambiguous wording, multi-step logic, misspelled channel names, disguised cross-channel rankings) are being added next.

## Limitations

- **Videos are grouped by length** (up to 3 minutes, or longer), not by type. The API has no Shorts flag, and YouTube's policy guide says not to guess a video's type. An earlier version did; it was removed on 2026-12-27. (`docs/how_it_was_built.pdf` still describes the November version.)
- **No early-day data for videos published before tracking began** (2026-11-25). Only later day-N values are known.
- **30-day maximum history** (API policy), so day-28 values are rare.
- **Public stats only:** no watch time, traffic sources or audience data (owner-only YouTube Analytics API).
- **Subscriber counts are rounded** by YouTube to 3 significant figures.

More detail: [docs/warehouse.md](docs/warehouse.md#known-limitations).
