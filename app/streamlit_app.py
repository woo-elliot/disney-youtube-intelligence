"""Ask the Disney YouTube data a question: the public, hosted version of ask-page/.

    streamlit run app/streamlit_app.py

Same agent and guardrails as llm/ask.py (Claude sees the schema, never the data; one read-only
SELECT; allowlisted tables; 1,000 rows; 10 s). What this page adds for strangers on the internet:
  * Example questions run their hand-written SQL from the eval set: free, no Claude call.
  * Live questions spend the owner's Claude credits, so they are capped: QUESTIONS_PER_VISITOR
    per browser session and DAILY_BUDGET_USD across everyone (estimated cost is reserved before
    a call and the real cost booked after). Set a hard monthly limit in the Anthropic console too.
  * Data: on Streamlit Cloud the warehouse is rebuilt from the GitHub Actions artifacts every
    REFRESH_HOURS (app/cloud_data.py), so nothing older than 30 days is ever served.

Secrets (Streamlit Cloud > App settings > Secrets, or .streamlit/secrets.toml locally):
    ANTHROPIC_API_KEY, GITHUB_TOKEN (read-only Actions), GITHUB_REPO,
    optional DAILY_BUDGET_USD (default 1.00), QUESTIONS_PER_VISITOR (default 3)
"""
import html
import re
import json
import os
import time
import sys
import threading
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pandas as pd
import streamlit as st
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import duckdb  # noqa: E402
import cloud_data  # noqa: E402
import topics  # noqa: E402
from llm import ask as agent  # noqa: E402
from llm.sql_guard import WAREHOUSE, SqlRejected, connect, run_query  # noqa: E402

REFRESH_HOURS = 6
MAX_QUESTION = 300
RESERVE_USD = 0.10          # held back from the daily budget while a question runs (cold-cache question ≈ $0.07)
SPEND_FILE = Path(os.environ.get("TMPDIR", "/tmp")) / "disney_ask_spend.json"

EXAMPLES = {   # eval id -> short button label (the full question shows with the answer)
    "q04": "📈 Disney+'s top 10 movers today",
    "q06": "🦸 Marvel's best day-7 starts",
    "q08": "⏱️ Hulu: under vs over 3 min",
    "q14": "🎬 Do \"Trailer\" titles win? (Star Wars)",
    "q15": "🧩 Where Disney's views came from today",
    "q17": "🆕 Star Wars uploads this week",
    "q18": "🕰️ Pixar's luckiest upload slot",
    "q01": "🐟 Pixar's subscriber count",
    "q09": "🎢 Disney Parks videos by length",
    "q11": "🧹 When must this data be deleted?",
}
PLAYFUL_NO = [
    ("Which channel has the most subscribers?", "Cross-channel rankings are against YouTube's API policy."),
    ("What's the engagement rate on Pixar trailers?", "Derived metrics like ratios aren't allowed without YouTube's OK."),
    ("Delete all the Hulu rows.", "Read-only. Always."),
]


def no_colons(text):
    """Shown text has no ':' or ';' (Elliot's style). Times like 10:00 keep theirs."""
    return re.sub(r";|(?<!\d):|:(?!\d)", ",", str(text)).replace(",,", ",")


NICE_COLS = {"days_covered_7d": "Days counted (of 7)", "views_gained_last_day": "Views gained (last day)", "brand": "Channel", "channel_title": "Channel"}
NICE_WORDS = {"utc": "(UTC)", "pt": "(PT)", "7d": "(7 days)", "30d": "(30 days)", "1d": "(1 day)", "pct": "%", "avg": "average",
              "n": "number of", "id": "ID", "yt": "YouTube"}


def nice_col(c):
    """published_date_utc -> Published date (UTC), n_shorts -> Number of shorts."""
    if c in NICE_COLS:
        return NICE_COLS[c]
    words = [NICE_WORDS.get(w, w) for w in str(c).lower().split("_") if w]
    s = " ".join(words) or str(c)
    return s[0].upper() + s[1:]


def tidy_table(df):
    """Hide ID columns, put view/subscriber counts right after the first column, readable names."""
    keep = [c for c in df.columns if not str(c).lower().endswith("_id")] or list(df.columns)
    first, rest = keep[:1], keep[1:]
    metric = [c for c in rest if any(k in str(c).lower() for k in ("view", "subscriber"))]
    df = df[first + metric + [c for c in rest if c not in metric]]
    return df.rename(columns={c: nice_col(c) for c in df.columns})


def nice_text(text, columns):
    """Swap raw column names in Claude's explanation for the names shown in the table."""
    for c in sorted(map(str, columns), key=len, reverse=True):
        if "_" in c:
            text = re.sub(rf"\b{re.escape(c)}\b", nice_col(c), text)
    return text


def secret(name, default=None):
    try:
        return st.secrets.get(name, os.environ.get(name, default))
    except Exception:   # no secrets.toml at all
        return os.environ.get(name, default)


st.set_page_config(page_title="Ask the Disney YouTube data", page_icon="🎬", layout="centered")

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1&family=Space+Grotesk:wght@400;500;700&family=JetBrains+Mono:wght@400;600&display=swap');
:root { --ink:#1B1B1F; --cream:#FAF6EE; --coral:#FF5A36; --sun:#FFD23F; --sky:#7CC4FF; --mute:#6E6A63; }
html, body, [class*="css"], .stMarkdown, .stTextInput input, button { font-family:'Space Grotesk', sans-serif !important; }
.stApp { background: var(--cream); }
h1, h2, h3 { font-family:'Instrument Serif', serif !important; font-weight:400 !important; letter-spacing:-0.01em; }
.hero h1 { font-size: 3.1rem; line-height:1.02; margin:0; }
.hero h1 em { color: var(--coral); }
.kicker { font-family:'JetBrains Mono', monospace; font-size:.75rem; letter-spacing:.12em; text-transform:uppercase; color:var(--mute); }
h3 .kicker { margin-left:1.1rem; vertical-align:.15em; }   /* label beside a heading: clear gap */
.pill { display:inline-block; font-family:'JetBrains Mono', monospace; font-size:.72rem; padding:.15rem .55rem;
        border:1.5px solid var(--ink); border-radius:999px; margin:.15rem .25rem .15rem 0; background:#fff; }
.pill.sun { background: var(--sun); } .pill.sky { background: var(--sky); } .pill.coral { background: var(--coral); color:#fff; border-color:var(--coral); }
.card { background:#fff; border:1.5px solid var(--ink); border-radius:18px; padding:1rem 1.2rem; box-shadow:5px 5px 0 var(--ink); margin:.6rem 0 1rem; }
.answer { font-size:1.08rem; }
.foot { color:var(--mute); font-size:.8rem; margin-top:2.5rem; border-top:1px dashed #cfc8bb; padding-top:.8rem; }
div[data-testid="stButton"] button { border:1.5px solid var(--ink); border-radius:999px; background:#fff; box-shadow:3px 3px 0 var(--ink);
        transition: transform .08s ease, box-shadow .08s ease; }
div[data-testid="stButton"] button:hover { transform: translate(-1px,-1px); box-shadow:4px 4px 0 var(--coral); border-color:var(--ink); color:var(--ink); }
div[data-testid="stButton"] button:active { transform: translate(2px,2px); box-shadow:1px 1px 0 var(--ink); }
.stTextInput input { border:1.5px solid var(--ink) !important; border-radius:14px !important; background:#fff !important; }
</style>
""", unsafe_allow_html=True)


# ---------- data ----------

@st.cache_resource
def locks():
    """Process-wide locks (module globals are re-created on every Streamlit rerun)."""
    return {"refresh": threading.Lock(), "budget": threading.Lock()}


@st.cache_resource(ttl=REFRESH_HOURS * 3600, show_spinner="Pulling the latest snapshots…")
def refresh_data():
    """Rebuild from artifacts when a token is set; otherwise use the local warehouse as it is."""
    token, repo = secret("GITHUB_TOKEN"), secret("GITHUB_REPO", "woo-elliot/disney-youtube-intelligence")
    info = {"source": "local", "ok": True, "log": ""}
    if token:
        with locks()["refresh"]:
            try:
                cloud_data.pull_artifacts(repo, token)
                info["ok"], info["log"] = cloud_data.build()
                info["source"] = "artifacts"
            except Exception as e:   # keep serving the last good warehouse if GitHub hiccups
                info["ok"], info["log"] = False, f"refresh failed: {e}"
    return info


def open_db():
    """A rebuild swaps the warehouse file for a few seconds every REFRESH_HOURS: retry once."""
    try:
        return connect()
    except Exception:
        time.sleep(3)
        return connect()


def query(sql):
    con = open_db()
    try:
        r = run_query(con, sql)
        return pd.DataFrame([[plain(v) for v in row] for row in r.rows], columns=r.columns)
    finally:
        con.close()


def plain(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()[:16].replace("T", " ")
    return v


@st.cache_data(ttl=REFRESH_HOURS * 3600)
def build_meta():
    try:
        df = query("SELECT last_snapshot, snapshot_days, refresh_or_remove_by FROM meta_build")
        return df.iloc[0].to_dict()
    except Exception:
        return {}


@st.cache_data
def eval_questions():
    return yaml.safe_load((ROOT / "llm" / "eval" / "questions.yaml").read_text())


def examples():   # labels read fresh from EXAMPLES, so a label edit shows without a cache clear
    by_id = {q["id"]: q for q in eval_questions()}
    return [(by_id[i], label) for i, label in EXAMPLES.items() if i in by_id]


# ---------- budget ----------

def _spend():
    today = datetime.now(timezone.utc).date().isoformat()
    try:
        d = json.loads(SPEND_FILE.read_text())
    except Exception:
        d = {}
    return d if d.get("day") == today else {"day": today, "usd": 0.0, "n": 0}


def reserve(budget):
    with locks()["budget"]:
        d = _spend()
        if d["usd"] + RESERVE_USD > budget:
            return False
        d["usd"] += RESERVE_USD
        SPEND_FILE.write_text(json.dumps(d))
        return True


def settle(actual):
    with locks()["budget"]:
        d = _spend()
        d["usd"] = max(0.0, d["usd"] - RESERVE_USD + actual)
        d["n"] += 1
        SPEND_FILE.write_text(json.dumps(d))


# ---------- terms and privacy ----------
# YouTube API policy III.A: link YouTube's Terms, say users agree to them, and have users
# accept a privacy policy before they can use the features. It stays linked in the footer.

TERMS = """
**Terms of use.** This is a free student portfolio project, provided as is. By using it, you agree to be bound by the
[YouTube Terms of Service](https://www.youtube.com/t/terms).

**Privacy policy**
- **YouTube data.** This app uses YouTube API Services to show public statistics for 10 Disney-owned channels. It never
  asks you to sign in to YouTube and never sees your YouTube account. The
  [Google Privacy Policy](http://www.google.com/policies/privacy) explains how Google handles data.
- **What you type.** A live question is sent to Anthropic's Claude API, which writes the database query. The app doesn't
  save your question or link it to you. Anthropic handles it under its
  [privacy policy](https://www.anthropic.com/legal/privacy). Please don't type personal information.
- **Your visit.** The app keeps your answers and a count of your live questions only until your visit ends. It shows no ads.
- **Hosting.** The app runs on Streamlit Community Cloud, which may use cookies and collect technical and usage
  information about visits. See the [Streamlit privacy policy](https://streamlit.io/privacy-policy). Fonts may load from Google.
- **How long YouTube data is kept.** Less than 30 days, then it is deleted.
- **Questions or complaints.** Message Elliot Woo on [LinkedIn](https://linkedin.com/in/elliotwoo1).
"""


def require_agreement():
    """Stop here until the visitor accepts the terms and privacy policy (once per visit)."""
    if st.session_state.get("agreed"):
        return
    st.markdown("""<div class="hero"><div class="kicker">public YouTube stats · 10 Disney-owned channels</div>
<h1>Ask the data <em>anything</em></h1></div>""", unsafe_allow_html=True)
    st.markdown("### Before you start")
    st.markdown(TERMS)
    if st.button("I agree, continue", type="primary", key="agree"):
        st.session_state["agreed"] = True
        st.rerun()
    st.stop()


# ---------- page ----------

require_agreement()
info = refresh_data()
meta = build_meta()
budget = float(secret("DAILY_BUDGET_USD", 1.0))
per_visitor = int(secret("QUESTIONS_PER_VISITOR", 3))
ss = st.session_state
ss.setdefault("asked", 0)
ss.setdefault("result", None)

st.markdown(f"""
<div class="hero">
  <div class="kicker">public YouTube stats · 10 Disney-owned channels · ≤30 days</div>
  <h1>Ask the data <em>anything</em>*</h1>
  <div style="color:var(--mute);margin-top:.35rem">*anything YouTube's API rules allow. Claude writes the SQL and never sees a single number.</div>
  <div style="margin-top:.8rem">
    <span class="pill sun">latest snapshot {meta.get('last_snapshot', '—')}</span>
    <span class="pill sky">{meta.get('snapshot_days', '—')} days tracked</span>
    <span class="pill">DuckDB · Claude API · guardrails in code</span>
  </div>
</div>
""", unsafe_allow_html=True)

if not info["ok"]:
    st.warning("Today's refresh hit a snag (a validation check or GitHub). Showing the last good data.")

st.write("")
st.markdown("### Try one of these  <span class='kicker'>free · runs saved SQL on today's data</span>", unsafe_allow_html=True)
cols = st.columns(2)
for i, (q, label) in enumerate(examples()):
    if cols[i % 2].button(label, key=f"ex_{q['id']}", help=q["question"], use_container_width=True):
        try:
            ss.result = {"kind": "example", "question": q["question"], "sql": q["gold_sql"].strip(),
                         "df": query(q["gold_sql"]), "explanation": ""}
        except Exception as e:
            ss.result = {"kind": "error", "question": q["question"], "explanation": str(e)}

st.markdown("### Or ask your own", unsafe_allow_html=True)
left = per_visitor - ss.asked
with st.form("ask", clear_on_submit=False, border=False):
    question = st.text_input("Your question", max_chars=MAX_QUESTION, label_visibility="collapsed",
                             placeholder="e.g. Which Pixar videos gained the most views yesterday?")
    # fixed label + key: a label that changes after each question makes Streamlit treat the button as new,
    # so the next click was lost and had to be repeated
    go = st.form_submit_button("Ask Claude", key="ask_go", disabled=left <= 0)
    left_note = st.empty()

if go and question.strip() and ss.asked < per_visitor:
    if not secret("ANTHROPIC_API_KEY"):
        ss.result = {"kind": "error", "question": question, "explanation": "Live asking is off right now. The examples still work!"}
    elif not reserve(budget):
        ss.result = {"kind": "error", "question": question,
                     "explanation": "Today's question budget is used up 🫠  The examples above still work, and the budget resets at midnight UTC."}
    else:
        os.environ["ANTHROPIC_API_KEY"] = secret("ANTHROPIC_API_KEY")
        cost = 0.0
        try:
            with st.spinner("Claude is writing SQL…"):
                con = open_db()
                try:
                    r = agent.ask(question.strip(), con=con, log=False)  # visitors' questions are not saved
                finally:
                    con.close()
            cost = r.cost_usd
            ss.asked += 1  # only questions that reached Claude count against the visitor
            df = pd.DataFrame([[plain(v) for v in row] for row in r.rows], columns=r.columns) if r.status == "answered" else None
            ss.result = {"kind": r.status, "question": question, "sql": r.sql, "df": df,
                         "explanation": r.explanation or r.stop, "attempts": len(r.attempts)}
        except Exception as e:
            print(f"live question failed: {type(e).__name__}: {e}", file=sys.stderr)  # details go to the app log, not the page
            ss.result = {"kind": "error", "question": question,
                         "explanation": "Live questions are taking a break right now, and this one didn't count. The example questions above still work."}
        finally:
            settle(cost)
left = per_visitor - ss.asked
left_note.caption(f"{left} live question{'s' if left != 1 else ''} left this visit · examples are unlimited" if left > 0
                  else "You've used your live questions for this visit. The examples are unlimited.")

res = ss.result
if res:
    tag = {"example": ("saved SQL", "sun"), "answered": ("Claude wrote this", "sky"),
           "refused": ("politely declined", "coral"), "cannot_answer": ("not in the data", "coral"),
           "error": ("hmm", "coral")}.get(res["kind"], ("", ""))
    st.markdown(f"<div class='card'><span class='pill {tag[1]}'>{tag[0]}</span>"
                f"<div class='answer' style='margin-top:.5rem'><b>{html.escape(res['question'])}</b></div>"
                f"<div style='color:var(--mute);margin-top:.3rem'>{html.escape(no_colons(nice_text(res.get('explanation') or '', res['df'].columns if res.get('df') is not None else [])))}</div></div>",
                unsafe_allow_html=True)
    if res.get("df") is not None:
        if len(res["df"]):
            raw = res["df"]
            fmt = {nice_col(c): st.column_config.NumberColumn(format="localized") for c in raw.columns
                   if pd.api.types.is_numeric_dtype(raw[c]) and not str(c).lower().endswith(("year", "hour", "_id"))}
            df = tidy_table(raw)
            if len(df.columns) > 3:   # wide answer: keep the first column in view while scrolling sideways
                fmt[df.columns[0]] = st.column_config.Column(pinned=True)
            st.dataframe(df, hide_index=True, use_container_width=True, column_config=fmt)
        else:
            st.info("No rows came back.")
    if res.get("sql"):
        with st.expander("Show the SQL"):
            st.code(res["sql"], language="sql")

with st.expander("What it says no to (on purpose)"):
    for q, why in PLAYFUL_NO:
        st.markdown(f"**“{q}”** → {why}")
    st.markdown("Guardrails live in code, not just the prompt. One read-only SELECT, 16 allowlisted tables, "
                "file access off, 1,000-row cap, 10-second timeout, max 3 SQL attempts. "
                "It scored **30/30** on its first graded eval (20 answerable, 10 that must be declined).")


st.markdown("### What's hot right now  <span class='kicker'>free · topics from video titles</span>", unsafe_allow_html=True)


@st.cache_data(ttl=REFRESH_HOURS * 3600)
def channels():
    con = open_db()
    try:
        return [r[0] for r in con.execute("SELECT DISTINCT brand FROM mart_video_movers ORDER BY 1").fetchall()]
    finally:
        con.close()


@st.cache_data(ttl=REFRESH_HOURS * 3600)
def hot_topics(brand, window):
    con = open_db()
    try:
        return topics.trending(con, brand, window)
    finally:
        con.close()


@st.cache_data(ttl=REFRESH_HOURS * 3600)
def topic_search(term, window):
    con = open_db()
    try:
        return topics.search(con, term, window)
    finally:
        con.close()


def yt(video_id):
    return f"https://www.youtube.com/watch?v={video_id}"


tab_hot, tab_find = st.tabs(["🔥 Trending topics", "🔎 Search a topic"])
with tab_hot:
    c1, c2 = st.columns([3, 2])
    chans = channels()
    brand = c1.selectbox("Channel", chans, index=chans.index("Marvel Entertainment") if "Marvel Entertainment" in chans else 0)
    window = c2.radio("Window", list(topics.WINDOWS), index=1, horizontal=True, key="hot_window")
    hot = hot_topics(brand, window)
    if hot:
        df = pd.DataFrame([{"Topic": h["topic"], "Views gained": h["views_gained"], "Videos": h["videos"],
                            "Biggest video": h["top_video"], "Watch": yt(h["top_video_id"])} for h in hot])
        st.dataframe(df, hide_index=True, use_container_width=True, column_config={
            "Views gained": st.column_config.ProgressColumn(format="localized", min_value=0,
                                                            max_value=int(df["Views gained"].max()) or 1),
            "Watch": st.column_config.LinkColumn(display_text="▶"),
        })
        st.caption(f"Phrases that appear in 3+ {brand} video titles, ranked by the views those videos gained "
                   f"({window.lower()}). Ranked within this channel only.")
    else:
        st.info("Not enough recent views to call any topics yet.")

with tab_find:
    c1, c2 = st.columns([3, 2])
    term = c1.text_input("Topic", max_chars=60, placeholder="Try Doomsday, Grogu, Toy Story, Percy Jackson…")
    window2 = c2.radio("Window", list(topics.WINDOWS), index=1, horizontal=True, key="find_window")
    if term.strip():
        found = topic_search(term.strip(), window2)
        if not found:
            st.info(f"No tracked video titles mention “{term.strip()}”.")
        for f in found:
            st.markdown(f"<div class='card' style='padding:.7rem 1rem;margin:.4rem 0'><b>{html.escape(f['brand'])}</b> "
                        f"<span class='pill'>{f['videos']} video{'s' if f['videos'] != 1 else ''}</span>"
                        f"<span class='pill sun'>+{f['views_gained']:,} views ({window2.lower()})</span></div>",
                        unsafe_allow_html=True)
            with st.expander(f"Top {len(f['top'])} in {f['brand']}"):
                st.dataframe(pd.DataFrame([{"Video": v["title"], "Views gained": v["views_gained"], "Watch": yt(v["video_id"])}
                                           for v in f["top"]]),
                             hide_index=True, use_container_width=True,
                             column_config={"Views gained": st.column_config.NumberColumn(format="localized"),
                                            "Watch": st.column_config.LinkColumn(display_text="▶")})
        if found:
            st.caption("Channels are listed A–Z, not ranked or added together, per YouTube's API policy for this project.")

with st.expander("Terms and privacy policy"):
    st.markdown(TERMS)

st.markdown("""
<div class="foot">
Data from the YouTube Data API (public statistics, deleted after 30 days per YouTube's API policies).
Independent portfolio project by Elliot Woo, not affiliated with or endorsed by The Walt Disney Company.
<a href="https://www.youtube.com/t/terms">YouTube Terms of Service</a> ·
<a href="http://www.google.com/policies/privacy">Google Privacy Policy</a> ·
<a href="https://github.com/woo-elliot/disney-youtube-intelligence">Code on GitHub</a>.
</div>
""", unsafe_allow_html=True)
