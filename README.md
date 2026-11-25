# Disney Brand YouTube Intelligence

A small, end-to-end version of a brand analytics BI stack built on **public YouTube data** from Disney's brand channels: an API ingestion pipeline, a DuckDB star schema, data validation, an LLM natural-language-to-SQL agent, and a Tableau dashboard, all built to follow YouTube's API policies (see [Data policy](#data-policy)).

> **Disclaimer:** This is an independent portfolio project using publicly available data from the YouTube Data API v3. It is not affiliated with, sponsored by, or endorsed by The Walt Disney Company or any of its brands. Brand names are used only to identify public channels. No logos or trademarked artwork are used.

Built with **Claude Code** (AI-assisted development).

## Status

| Phase | What | Status |
|---|---|---|
| 0 | Repo setup, API key | Done |
| 1 | Channel config (verified handles → channel IDs) | Done: 10/10 resolved |
| 2 | Daily ingestion + GitHub Actions schedule | Done: daily at 14:00 UTC since 2026-11-25 |
| 3 | DuckDB warehouse (staging → dims/facts → marts) + validation | Not started |
| 4 | Exports + Tableau build guide + UX style guide | Not started |
| 5 | LLM layer (NL-to-SQL agent + eval) | Not started |
| 6 | Docs + executive memo | Not started |

## How the project maps to the job posting

| Job requirement (paraphrased) | What proves it in this project |
|---|---|
| Extract and manage data from YouTube's API and reporting systems | `ingest/` pipeline using the YouTube Data API v3 |
| Know YouTube-specific dimensions, metrics and reporting schemas | `docs/data_dictionary.md` + `docs/youtube_schema_notes.md` |
| Combine disparate sources with SQL into coherent outputs | DuckDB star schema + SQL marts |
| Data integration, warehousing, migration | Raw → staging → marts layering; daily snapshots build a time series |
| Data governance, documentation, validation and QA | Data dictionary, validation checks, quota/run logging, and API-policy compliance enforced in code |
| BI dashboards, performance optimization, UX standardization | Tableau dashboard + `docs/dashboard_ux_style_guide.md` + pre-aggregated marts |
| Platform-native APIs for TikTok, IG, FB, Threads, X | `docs/cross_platform_api_notes.md` + hand-collected sample |
| LLM-powered analytics, prompt engineering, agentic workflows | NL-to-SQL agent with self-correction, guardrails and a graded eval set |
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
python ingest/snapshot.py           # daily: ~220 units (weekly top-50 re-pick ~1,900)
```

_(Pipeline commands added as each phase lands.)_

## Decisions that differ from the brief

- **Dashboard tool: Tableau Public instead of Power BI Desktop.** Power BI Desktop is Windows-only, and the project is built on a Mac. Tableau Public is free, runs natively on macOS, and publishes a shareable link. The data is public, so a public workbook is fine. Power BI concepts (star schema, measures, Import vs. DirectQuery) are still covered in the build guide, mapped to their Tableau equivalents (relationships, calculated fields, extracts vs. live).

- **No YouTube comment collection or sentiment analysis, and no non-Disney comparison channels.** Both were in the original brief and were dropped for API-policy reasons (below).

## Data policy

This project follows the [YouTube API Services Developer Policies](https://developers.google.com/youtube/terms/developer-policies) and the [policy guide](https://developers.google.com/youtube/terms/developer-policies-guide) strictly. Wherever a rule was ambiguous, the stricter reading was used. Each rule below is enforced in code or design.

| Rule (policy section) | How this project complies |
|---|---|
| Public API data, statistics included, may be stored for at most 30 days (III.E.4.b, d) | `snapshot.py` deletes local raw files older than 30 days on every run. GitHub Actions stores snapshots as artifacts with `retention-days: 30`. No YouTube data is ever committed to git, because git history is permanent. `config/channels.yaml` holds identifiers only. The 3–4 week analysis window fits inside the limit. |
| No new or derived metrics without YouTube's approval (III.E.4.h) | Only metrics the policy guide lists as acceptable: raw counts, increases (e.g. views gained since publish, subscribers gained), and simple averages (e.g. average daily views). No engagement rates, ratios or scores. |
| No ranking or tracking views between different channels (policy guide); combining data only across channels of the same content owner (III.E.2.a) | Only Disney-owned channels are tracked. Each channel's metrics are shown on their own, with no cross-channel totals or leaderboards. Rankings exist only within a single channel. |
| Comment text is API data under the same limits; no derived data from it | Comments are not collected. (An early version pulled comments for a planned sentiment classifier. That was removed and the data deleted.) |
| Show that YouTube is the source (III.F.2.a) | Every dashboard page cites "Source: YouTube Data API". Any published dashboard is refreshed or taken down within 30 days of its data. |
| Never expose API credentials (III.D.4) | Key in a git-ignored `.env` locally and an encrypted Actions secret in CI. |

## Dashboard

_(Screenshots and Tableau Public link added in Phase 4.)_

## LLM evaluation

_(NL-to-SQL agent accuracy on a graded question set added in Phase 5.)_

## Limitations

_(Filled in as the project develops: e.g., no official Shorts flag, no early-day velocity for videos published before tracking began, public stats only, with no watch time or traffic sources.)_
