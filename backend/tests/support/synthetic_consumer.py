"""Synthetic consumer comments for the synthetic Brightleaf Oat Co. (all invented: brands,
handles, comments and links). Shaped like an Apify YouTube-comments Actor dataset."""
from __future__ import annotations

BRAND = "Brightleaf"
TERMS = {"brand": ["Brightleaf"], "alias": ["Brightleaf Oat"], "product": ["Brightleaf Barista", "Oat Milk Original"],
         "competitor": ["Avenly", "PureGrain"], "misspelling": ["Brightleef", "Bright leaf"],
         "campaign": ["Morning Ritual"], "hashtag": ["#BrightleafMornings"], "exclude": ["brightleaf solar"]}

_V = "https://www.youtube.com/watch?v=bl{v}"


def _c(i, text, author, *, video=1, kind="comment", reply_to=None, date="2026-10-0{d}T10:00:00Z", d=1, votes=0):
    return {"cid": f"c{i}", "type": kind, "videoId": f"bl{video}", "url": f"{_V.format(v=video)}&lc=c{i}",
            "text": text, "author": author, "replyTo": reply_to or f"bl{video}",
            "date": date.format(d=d), "votes": votes}


def dataset() -> list[dict]:
    rows = [{"cid": "bl1", "type": "post", "videoId": "bl1", "url": _V.format(v=1), "author": "BrightleafOfficial",
             "text": "Brightleaf Barista launch #BrightleafMornings", "date": "2026-09-28T09:00:00Z", "votes": 120},
            {"cid": "bl2", "type": "post", "videoId": "bl2", "url": _V.format(v=2), "author": "FoodReviewsDaily",
             "text": "Honest review: Brightleaf Oat Milk Original vs Avenly", "date": "2026-10-02T09:00:00Z"}]
    leaks = ["The Brightleaf carton leaked all over my bag, packaging is terrible",
             "Second Brightleaf pack that arrived leaking, the seal is broken",
             "Brightleaf Barista tastes great but the packaging leaks every time",
             "Why does Brightleaf packaging leak so much? disappointed",
             "Brightleaf box arrived damaged and leaking again",
             "packaging leak on my Brightleaf order, waste of money"]
    rows += [_c(10 + i, t, f"leakuser{i % 5}", d=(i % 9) + 1) for i, t in enumerate(leaks)]
    health = ["Got a rash after drinking Brightleaf Oat Milk Original, anyone else?",
              "Brightleaf made my stomach upset, felt sick after two glasses",
              "My kid was allergic to Brightleaf Barista, had to stop"]
    rows += [_c(20 + i, t, f"parent{i}", video=2, d=i + 2) for i, t in enumerate(health)]
    switching = ["Switched to Avenly after the Brightleaf leaks, never again",
                 "stopped buying Brightleaf, switched to PureGrain",
                 "Moved to Avenly, Brightleaf got too expensive",
                 "never again Brightleaf, switching to Avenly",
                 "I switched to PureGrain, Brightleaf quality dropped"]
    rows += [_c(30 + i, t, f"switcher{i % 4}", video=2, d=i + 3) for i, t in enumerate(switching)]
    positive = ["Brightleaf Barista is amazing in coffee, best oat milk I have tried",
                "Love Brightleaf, ordered again this week",
                "Brightleaf better than Avenly for lattes, so creamy",
                "Bought again, Brightleaf Oat Milk Original is my go-to",
                "Brightleaf bahut accha hai, recommend",
                "#BrightleafMornings campaign is fun, love the Morning Ritual ads",
                "Want to try Brightleaf Barista after this video",
                "Where can I buy Brightleaf in Pune? must try",
                "Brightleaf tastes fresh and creamy, worth it",
                "Stocking up on Brightleaf for the month",
                "Brightleaf Barista froths perfectly, excellent",
                "Brightleaf is good value for money",
                "Great oat milk, Brightleaf all the way",
                "My family loves Brightleaf Oat Milk Original",
                "Brightleaf is not bad at all, quite tasty"]
    rows += [_c(40 + i, t, f"fan{i}", video=1 + i % 2, d=(i % 9) + 1, votes=i) for i, t in enumerate(positive)]
    neutral = ["Brightleaf price is 199 here", "Does Brightleaf ship to Chennai?",
               "Brightleaf vs Avenly, which one has less sugar?", "Saw Brightleaf at the store today",
               "Brightleaf Barista or Original for tea?", "Brightleaf solar panels are great"]   # last: excluded term
    rows += [_c(60 + i, t, f"curious{i}", d=(i % 9) + 1) for i, t in enumerate(neutral)]
    rows.append({"cid": "x1", "type": "comment", "url": "https://www.instagram.com/p/brightleaf/",
                 "text": "Brightleaf on IG", "author": "ig"})                       # out of scope: dropped
    rows.append(_c(10, leaks[0], "leakuser0", d=1))                               # exact repeat: deduplicated
    return rows
