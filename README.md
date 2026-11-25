# Disney Brand YouTube Intelligence

A small, end-to-end version of a brand analytics BI stack built on **public YouTube data** from Disney's brand channels: an API ingestion pipeline, a DuckDB star schema, data validation, an LLM comment classifier, a natural-language-to-SQL agent, and a Tableau dashboard.

> **Disclaimer:** This is an independent portfolio project using publicly available data from the YouTube Data API v3. It is not affiliated with, sponsored by, or endorsed by The Walt Disney Company or any of its brands. Brand names are used only to identify public channels. No logos or trademarked artwork are used.

Built with **Claude Code** (AI-assisted development).

## Status

| Phase | What | Status |
|---|---|---|
| 0 | Repo setup, API key | Done |
| 1 | Channel config (verified handles → channel IDs) | Done: 10/10 resolved |
| 2 | Daily ingestion + GitHub Actions schedule | Pipeline working locally; GitHub setup pending |
| 3 | DuckDB warehouse (staging → dims/facts → marts) + validation | Not started |
| 4 | Exports + Tableau build guide + UX style guide | Not started |
| 5 | LLM layer (comment classifier + eval, NL-to-SQL agent) | Not started |
| 6 | Docs + executive memo | Not started |

## How the project maps to the job posting

| Job requirement (paraphrased) | What proves it in this project |
|---|---|
| Extract and manage data from YouTube's API and reporting systems | `ingest/` pipeline using the YouTube Data API v3 |
| Know YouTube-specific dimensions, metrics and reporting schemas | `docs/data_dictionary.md` + `docs/youtube_schema_notes.md` |
| Combine disparate sources with SQL into coherent outputs | DuckDB star schema + SQL marts |
| Data integration, warehousing, migration | Raw → staging → marts layering; daily snapshots build a time series |
| Data governance, documentation, validation and QA | Data dictionary, automated validation checks, quota/run logging |
| BI dashboards, performance optimization, UX standardization | Tableau dashboard + `docs/dashboard_ux_style_guide.md` + pre-aggregated marts |
| Platform-native APIs for TikTok, IG, FB, Threads, X | `docs/cross_platform_api_notes.md` + hand-collected sample |
| LLM-powered analytics, prompt engineering, agentic workflows | Comment theme/sentiment classifier + NL-to-SQL agent |
| Preferred: AI-assisted dev tools | Built with Claude Code |
| Executive-level data storytelling | `deliverables/executive_memo.md` |

## Architecture

_(Mermaid diagram added in Phase 6.)_

## How to run

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then paste your YOUTUBE_API_KEY
python ingest/resolve_channels.py   # once: verify handles -> config/channels.yaml (10 units)
python ingest/snapshot.py           # daily: ~220 units (first run ~1,900: picks each channel's all-time top 50)
python ingest/comments.py           # as needed: top 30 recent trailers x 200 comments (~60 units)
```

_(Pipeline commands added as each phase lands.)_

## Decisions that differ from the brief

- **Dashboard tool: Tableau Public instead of Power BI Desktop.** Power BI Desktop is Windows-only, and the project is built on a Mac. Tableau Public is free, runs natively on macOS, and publishes a shareable link. The data is public, so a public workbook is fine. Power BI concepts (star schema, measures, Import vs. DirectQuery) are still covered in the build guide, mapped to their Tableau equivalents (relationships, calculated fields, extracts vs. live).

- **YouTube API data is kept for 30 days at most, and never in git.** The [YouTube API Services Developer Policies](https://developers.google.com/youtube/terms/developer-policies) (III.E.4) cap storage of public API data, statistics included, at 30 days. So:
  - `snapshot.py` deletes local raw files older than 30 days on every run.
  - GitHub Actions stores each day's snapshot as a workflow artifact with `retention-days: 30`, not as a commit (git history is permanent).
  - `config/channels.yaml` holds identifiers only.
  - The analysis window (3–4 weeks of daily snapshots) fits inside the limit.

## Dashboard

_(Screenshots and Tableau Public link added in Phase 4.)_

## LLM evaluation

_(Agreement with ~100 hand labels added in Phase 5.)_

## Limitations

_(Filled in as the project develops: e.g., no official Shorts flag, no early-day velocity for videos published before tracking began, public stats only, with no watch time or traffic sources.)_
