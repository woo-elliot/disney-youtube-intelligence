"""What's getting attention: trending topics within one channel, and a topic search.

No AI and no cost: plain Python over mart_video_movers (tracked videos: each channel's all-time
top 50 plus everything published in the last year).

A "topic" is a 1-3 word phrase that appears in the titles of at least MIN_VIDEOS of one channel's
videos, scored by the views those videos gained in the chosen window. Filler words, the channel's
own name and ordinary English single words are dropped, so what's left is mostly franchises, shows
and characters (Avengers Doomsday, Ahsoka, Percy Jackson). Overlapping phrases are merged: when two
phrases share most of their views, the longer, more specific one is kept.

YouTube API policy (README "Data policy"): topics are ranked only within one channel, and the search
lists channels A-Z side by side, never ranked or added together across channels.
"""
import collections
import gzip
import re
from functools import lru_cache
from pathlib import Path

MIN_VIDEOS = 3
WINDOWS = {"Last day": "views_gained_last_day", "Last 7 days": "views_gained_7d"}

# Public-domain word list (Webster's 2nd International via /usr/share/dict/web2), lowercase entries only.
# A single word that is an ordinary English word ("family", "happy") is not a topic on its own.
WORDS_FILE = Path(__file__).with_name("common_words.txt.gz")

STOP = set("""
a an the and or of to in on for with at by from is are be was were this that these those your you our it its as vs v new
official trailer trailers teaser teasers clip clips full episode episodes season seasons part ft feat x me my we i his her their
what how why who when where which can will just all one more not no up out into s t he she they them us do does did get got
here now first final last only every best ever back next day days week year years time times live stream streaming watch
theaters theater december november october january february march april may june july august september 2024 2025 2026 2027
premiere sneak peek behind scenes featurette exclusive look first-look shorts short video videos hd 4k presents
re ve ll d m official's don it's i'm that's there's let's
""".split())
CHANNEL_WORDS = {"disney", "marvel", "pixar", "hulu", "nat", "geo", "natgeo", "studios", "animation", "parks"}


@lru_cache(maxsize=1)
def common_words():
    with gzip.open(WORDS_FILE, "rt") as f:
        return frozenset(w.strip() for w in f if w.strip())


def _base(w):
    w = re.sub(r"'s$", "", w)
    return w.rstrip("'")


def _brand_words(brand):
    return set(re.findall(r"[a-z0-9+]+", brand.lower())) | CHANNEL_WORDS


def phrases(title, brand_words):
    """The candidate topic phrases in one title."""
    words = re.findall(r"[a-z0-9][a-z0-9'\-]*", title.lower().replace("\u2019", "'"))
    common = common_words()
    out = set()
    for n in (1, 2, 3):
        for i in range(len(words) - n + 1):
            g = words[i:i + n]
            if g[0] in STOP or g[-1] in STOP or any(w.isdigit() for w in g):
                continue
            if _base(g[0]) in brand_words or _base(g[-1]) in brand_words:
                continue
            if n == 1:
                w = _base(g[0])
                if len(w) < 3 or w in common or w.rstrip("s") in common:
                    continue
            out.add(" ".join(g))
    return out


def _display(phrase, titles):
    """The phrase as it is written in the titles (MCU, Spider-Man), falling back to Title Case."""
    pat = re.compile(r"(?<![\w'])" + r"[\s:|,\-]+".join(re.escape(w) for w in phrase.split()) + r"(?![\w'])", re.I)
    for title in titles:
        m = pat.search(title.replace("\u2019", "'"))
        if m and not m.group(0).isupper() or (m and len(phrase) <= 5):
            return m.group(0)
    return phrase.title()


def trending(con, brand, window="Last 7 days", k=10):
    """Top topics in one channel. Returns dicts: topic, views_gained, videos, top_video, top_video_id."""
    col = WINDOWS[window]
    rows = con.execute(
        f"SELECT video_id, title, COALESCE({col}, 0) FROM mart_video_movers WHERE brand = ?", [brand]).fetchall()
    bw = _brand_words(brand)
    views, titles, vids = {}, {}, collections.defaultdict(set)
    for vid, title, gained in rows:
        views[vid], titles[vid] = gained, title
        for p in phrases(title, bw):
            vids[p].add(vid)
    cand = [(sum(views[v] for v in s), p, s) for p, s in vids.items() if len(s) >= MIN_VIDEOS]
    cand.sort(key=lambda c: (-c[0], -len(c[1].split()), c[1]))
    picked = []
    for total, p, s in cand:
        if total <= 0:
            break
        for i, (t2, p2, s2) in enumerate(picked):
            if sum(views[v] for v in s & s2) >= 0.7 * min(total, t2):     # same story
                if len(p.split()) > len(p2.split()) and total >= 0.6 * t2:
                    picked[i] = (total, p, s)                             # keep the more specific phrase
                break
        else:
            picked.append((total, p, s))
        if len(picked) >= k:
            break
    picked.sort(key=lambda c: -c[0])     # a merge can swap in a phrase with fewer views
    out = []
    for total, p, s in picked:
        top = max(s, key=lambda v: views[v])
        out.append({"topic": _display(p, [titles[v] for v in s]), "views_gained": int(total), "videos": len(s),
                    "top_video": titles[top], "top_video_id": top})
    return out


def search(con, term, window="Last 7 days", per_channel=5):
    """Videos whose title contains `term`, per channel (channels A-Z, never ranked or totalled across).

    Returns [{"brand", "videos", "views_gained", "top": [{"title", "views_gained", "video_id"}]}].
    """
    term = (term or "").strip()[:60]
    if len(term) < 2:
        return []
    col = WINDOWS[window]
    rows = con.execute(
        f"""SELECT brand, video_id, title, COALESCE({col}, 0) AS g
            FROM mart_video_movers
            WHERE strpos(lower(title), lower(?)) > 0
            ORDER BY brand, g DESC""", [term]).fetchall()
    by = collections.OrderedDict()
    for brand, vid, title, g in rows:
        by.setdefault(brand, []).append({"title": title, "views_gained": int(g), "video_id": vid})
    return [{"brand": b, "videos": len(v), "views_gained": sum(x["views_gained"] for x in v), "top": v[:per_channel]}
            for b, v in by.items()]
