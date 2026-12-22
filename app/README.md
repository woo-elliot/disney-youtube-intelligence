# Ask the data (hosted)

`streamlit_app.py` is the public version of `ask-page/`: type a question in plain English, Claude writes one
read-only SQL query, and the answer table comes from the warehouse. Claude sees the schema, never the data.

- **Example buttons** run the hand-written SQL from the eval set: free, no Claude call.
- **Live questions** spend the owner's Claude credits, so they are capped: 3 per visitor session and a daily
  budget across everyone (default $1.00/day; a cold-cache question costs about $0.07, warm ones less).
  Also set a monthly spend limit on the API key's workspace in the Anthropic console: that is the hard stop.
- **Data**: every 6 hours the app downloads the unexpired GitHub Actions snapshot artifacts and rebuilds DuckDB
  (`cloud_data.py`), so it never serves anything older than 30 days and no YouTube data is ever committed.

## Deploy on Streamlit Community Cloud

1. share.streamlit.io → sign in with GitHub → **Create app** → this repo, branch `main`, main file `app/streamlit_app.py`.
2. **Advanced settings → Secrets**:
   ```toml
   ANTHROPIC_API_KEY = "sk-ant-..."      # a key from a workspace with a monthly spend limit
   GITHUB_TOKEN = "github_pat_..."       # fine-grained, this repo only, Actions: Read-only
   GITHUB_REPO = "woo-elliot/disney-youtube-intelligence"
   DAILY_BUDGET_USD = "1.00"
   QUESTIONS_PER_VISITOR = "3"
   ```
3. Deploy, then put the app URL in the main README ("Live demo").

## Run locally

```bash
.venv/bin/streamlit run app/streamlit_app.py     # uses data/warehouse.duckdb; no token needed
```

## What's hot right now

`topics.py` (no AI, no cost): trending topics within one channel (1-3 word title phrases in 3+ videos, scored by
views gained in the window; filler words, the channel's own name and ordinary English single words are dropped, and
overlapping phrases merged) and a title search listed channel by channel, A-Z. `common_words.txt.gz` is the lowercase
part of the public-domain Webster's 2nd word list (`/usr/share/dict/web2`). Tests: `tests/test_topics.py`.
