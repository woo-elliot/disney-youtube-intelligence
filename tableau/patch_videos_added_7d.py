"""Page 1 KPI tile: "Videos added (net)" -> "Videos added, last 7 days (net)".

    python tableau/patch_videos_added_7d.py        # edits tableau/disney_youtube_starter.twb in place

Why: the tile showed the change since the previous snapshot only. GitHub starts the daily run at
different hours, so that gap can be ~17 hours, and a net count (uploads minus removals) of 0 looked
broken. Seven days is a steadier window. It is still a plain increase (allowed by YouTube's policy
guide), not a derived metric.

The field is a FIXED LOD per channel, computed before the tile's "latest snapshot" and "selected
channel" filters, so the tile still shows a single number for the selected channel.
Running it twice is safe.
"""
from pathlib import Path

TWB = Path(__file__).resolve().parent / "disney_youtube_starter.twb"
CAPTION = "Videos added, last 7 days (net)"
FORMULA = ("{ FIXED [brand] : SUM(IF [snapshot_date] &gt; {FIXED : MAX([snapshot_date])} - 7 "
           "THEN [videos_added] END) }")
DECL = (f"<column caption='{CAPTION}' datatype='integer' default-format='n#,##0;-#,##0' "
        f"name='[Calc_videos_added_7d]' role='measure' type='quantitative'>"
        f"<calculation class='tableau' formula='{FORMULA}' /></column>")
OLD_DECL = ("<column caption='Videos added (net)' datatype='integer' default-format='n#,##0;-#,##0' "
            "name='[videos_added]' role='measure' type='quantitative' />")


def main():
    t = TWB.read_text(encoding="utf-8")
    if "Calc_videos_added_7d" in t:
        print("already patched")
        return
    # 1. the calculated field on the Brand daily data source (keep videos_added for the daily chart)
    ds = t.index("<datasource caption='Brand daily' inline='true' name='federated.brand_daily'")
    k = t.index(OLD_DECL, ds)
    t = t[:k + len(OLD_DECL)] + "\n      " + DECL + t[k + len(OLD_DECL):]
    # 2. the KPI sheet uses it instead of videos_added
    i = t.index("<worksheet name='P1 · KPI'")
    j = t.index("</worksheet>", i)
    s = t[i:j]
    assert s.count("[sum:videos_added:qk]") == 3 and s.count(OLD_DECL) == 1, "KPI sheet changed; patch by hand"
    s = s.replace(OLD_DECL, DECL)
    s = s.replace("<column-instance column='[videos_added]' derivation='Sum' name='[sum:videos_added:qk]'",
                  "<column-instance column='[Calc_videos_added_7d]' derivation='Sum' name='[sum:Calc_videos_added_7d:qk]'")
    s = s.replace("[sum:videos_added:qk]", "[sum:Calc_videos_added_7d:qk]")
    TWB.write_text(t[:i] + s + t[j:], encoding="utf-8")
    print(f"patched {TWB.name}")


if __name__ == "__main__":
    main()
