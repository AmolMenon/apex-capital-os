"""Reddit URL canonicalisation, promotional-pattern signals, evidence categories and the local evidence store.

Two groups:
  * synthetic: invented records, always run;
  * live collection: the seven records of the first live Clearpath run, read from the local (git-ignored)
    evidence file. No consumer text or account handle is committed: records are selected by structure. The
    group is skipped where the file is absent (e.g. CI). Point APEX_CI_LIVE_EVIDENCE at the file to run it
    elsewhere.
"""
from __future__ import annotations

import glob
import json
import os
import pathlib
import shutil
from datetime import datetime, timedelta

import pytest

from consumer_intel.discovery import adapters as AD
from consumer_intel.discovery import evidence_categories as EC
from consumer_intel.discovery import evidence_registry as ER
from consumer_intel.discovery import promo_signals as PS

pytestmark = pytest.mark.unit

BACKEND = pathlib.Path(__file__).resolve().parents[1]
VERDICT_WORDS = ("paid", "fake", "bot", "shill", "sock", "astroturf", "spam", "sponsored", "affiliat", "fraud",
                 "inauthentic", "bought", "scam")


# =========================================================================== URL canonicalisation (synthetic)
@pytest.mark.parametrize("raw,expected", [
    # video post: `url` is the media, the thread link is elsewhere
    ({"_type": "post", "id": "p1", "title": "t", "url": "https://v.redd.it/abc123",
      "threadUrl": "https://www.reddit.com/r/sub/comments/p1/slug/"}, "https://www.reddit.com/r/sub/comments/p1/slug/"),
    # site-relative permalink wins over an image link
    ({"title": "t", "url": "https://i.redd.it/x.jpg", "permalink": "/r/sub/comments/p2/slug/"},
     "https://www.reddit.com/r/sub/comments/p2/slug/"),
    # external link post with the thread in postUrl
    ({"title": "t", "url": "https://shop.example.com/p", "postUrl": "https://old.reddit.com/r/sub/comments/p3/s/?utm=x#c"},
     "https://www.reddit.com/r/sub/comments/p3/s/"),
    # comment that only has threadUrl (Clearpath)
    ({"_type": "comment", "body": "b", "parentId": "t3_p4", "threadUrl": "https://www.reddit.com/r/s/comments/p4/comment/c9/"},
     "https://www.reddit.com/r/s/comments/p4/comment/c9/"),
    # trudax-style record: url already the thread
    ({"dataType": "post", "title": "t", "url": "https://www.reddit.com/r/s/comments/p5/x/"},
     "https://www.reddit.com/r/s/comments/p5/x/"),
])
def test_reddit_url_is_the_canonical_thread(raw, expected):
    (r,) = AD.reddit(raw, {})
    assert r.review_url == expected


@pytest.mark.parametrize("v", ["https://v.redd.it/abc", "https://i.redd.it/x.png", "https://redd.it/abc",
                               "https://www.reddit.com/r/sub/", "https://example.com/r/s/comments/x/",
                               "ftp://www.reddit.com/r/s/comments/x/", "", None, 42])
def test_non_thread_links_are_not_canonical(v):
    assert AD.reddit_thread_url(v) is None


def test_record_without_any_reddit_link_keeps_no_url_and_is_not_rejected():
    (r,) = AD.reddit({"title": "t", "body": "b", "url": "https://v.redd.it/zzz"}, {})
    assert r.review_url is None and r.text == "b"


# =========================================================================== promotional patterns (synthetic)
T0 = datetime(2026, 11, 30, 12, 0, 0)


def rec(key, text, author, minutes=0, thread=None, karma=None, title=None, item_type="comment", community=None):
    return PS.SignalRecord(key=key, item_type=item_type, text=text, title=title, author_key=author,
                           published_at=T0 + timedelta(minutes=minutes), thread_key=thread or key,
                           community=community, author_karma=karma)


def assess(records):
    cats = {r.key: EC.categorise(r.text, r.title) for r in records}
    return PS.assess(records, promotional_content={k for k, c in cats.items() if EC.promotional_content(c)})


def signals_of(res, key):
    return {s["signal"] for s in res["records"][key]["signals"]}


def test_one_account_pushing_the_brand_across_threads_gets_review():
    rs = [rec("a", "I'd go with Acme, they ship everywhere and the clay mask is lovely.", "u1", 0, karma=3),
          rec("b", "Just get the Acme starter kit, it has most of your list.", "u1", 2, karma=3),
          rec("c", "Weather is nice today.", "u2", 5, karma=5000)]
    res = assess(rs)
    for k in ("a", "b"):
        assert res["records"][k]["attention"] == "review"
        assert {"same_account_multiple", "close_posting_times", "low_account_karma"} <= signals_of(res, k)
    assert res["records"]["c"]["attention"] == "none"


def test_cross_posted_question_is_a_note_not_a_review():
    q = "Has anyone tried Acme soap? I keep seeing their ads. Please suggest good options."
    rs = [rec("p1", q, "u1", 0, item_type="post", title="Need soap"),
          rec("p2", q, "u1", 900, item_type="post", title="Need soap")]
    res = assess(rs)
    assert signals_of(res, "p1") == {"near_identical_text", "same_account_multiple"}
    assert {res["records"][k]["attention"] for k in ("p1", "p2")} == {"note"}


def test_replies_in_one_thread_are_not_close_posting():
    rs = [rec("a", "I'd recommend Acme.", "u1", 0, thread="t1"), rec("b", "Yes, just get Acme.", "u1", 1, thread="t1")]
    assert "close_posting_times" not in signals_of(assess(rs), "a")


def test_near_identical_recommendations_from_different_accounts_get_review():
    t = "Honestly I'd go with Acme, the clay mask cleared my skin in a week and shipping was quick."
    res = assess([rec("a", t, "u1", 0, karma=4000), rec("b", t + " Great!", "u2", 600, karma=9000)])
    assert all(res["records"][k]["attention"] == "review" for k in ("a", "b"))
    assert signals_of(res, "a") == {"near_identical_text"}


def test_repeated_distinctive_phrase_is_reported_with_the_phrase():
    res = assess([rec("a", "They don't sell loose clay powder, only the mask.", "u1", 0),
                  rec("b", "Note that they don't sell loose clay at all.", "u2", 500)])
    (s,) = [s for s in res["signals"] if s["signal"] == "repeated_phrasing"]
    assert s["detail"]["phrases"] == ["they don't sell loose clay"] and s["detail"]["same_account"] is False


def test_generic_question_wording_is_not_repeated_phrasing():
    res = assess([rec("a", "Has anyone tried any good products from Acme?", "u1", 0),
                  rec("b", "Has anyone tried any good products for dry skin?", "u2", 500)])
    assert res["signals"] == []


def test_karma_is_only_used_when_reported():
    res = assess([rec("a", "I'd go with Acme.", "u1", 0), rec("b", "Just get Acme.", "u1", 60)])
    assert "low_account_karma" not in signals_of(res, "a")


def test_signal_output_never_contains_a_verdict():
    rs = [rec("a", "I'd go with Acme.", "u1", 0, karma=1), rec("b", "I'd go with Acme.", "u1", 1, karma=1),
          rec("c", "I'd go with Acme.", "u2", 2, karma=1)]
    res = assess(rs)
    body = json.dumps({k: v for k, v in res.items() if k != "disclaimer"}).lower()
    assert not [w for w in VERDICT_WORDS if w in body]
    assert {s["signal"] for s in res["signals"]} <= set(PS.SIGNALS)
    assert {r["attention"] for r in res["records"].values()} <= set(PS.ATTENTION_LEVELS)
    assert "not a finding" in res["disclaimer"]


# =========================================================================== evidence categories (synthetic)
@pytest.mark.parametrize("text,expected", [
    ("I've used Acme for a month and it worked for me.", {"first_hand_experience"}),
    ("Should I buy Acme or is it not worth it?", {"purchase_intent", "criticism"}),
    ("Has anyone tried Acme? Please suggest.", {"purchase_intent"}),
    ("I keep seeing Acme reels everywhere.", {"brand_awareness"}),
    ("Their 'first in India' claim got busted.", {"criticism"}),
    ("I'd go with Acme, you should try their mask.", {"recommendation"}),
    ("The weather in Pune is lovely.", set()),
])
def test_categories(text, expected):
    assert set(EC.categorise(text)) == expected


def test_possible_promotion_only_comes_from_the_pattern_layer():
    cats = EC.categorise("I'd go with Acme.")
    assert "possible_promotion" not in cats
    assert "possible_promotion" not in EC.with_promotion(cats, "note")
    assert "possible_promotion" in EC.with_promotion(cats, "review")
    assert set(EC.CATEGORIES) >= set(EC.with_promotion(cats, "review"))


# =========================================================================== evidence store (synthetic)
def evidence_file(tmp_path, **over):
    ev = {"actor_id": "clearpath/reddit-search-scraper", "run_id": "RUN1", "dataset_id": "DS1", "status": "SUCCEEDED",
          "input": {"query": '"Acme"'}, "limits": {"max_records": 10}, "records_retrieved": 2,
          "raw_items": [{"_type": "post", "id": "p1", "title": "Acme?", "body": "Has anyone tried Acme?",
                         "author": "someone", "createdAt": "2026-11-01T10:00:00+0000", "url": "https://v.redd.it/q",
                         "threadUrl": "https://www.reddit.com/r/s/comments/p1/acme/", "score": 3, "commentCount": 1},
                        {"_type": "comment", "id": "c1", "body": "", "parentId": "t3_p1",
                         "threadUrl": "https://www.reddit.com/r/s/comments/p1/comment/c1/"}],
          "final_run_reread": {"usage_total_usd": 0.002, "charged_event_counts": {"result-scraped": 2}}}
    ev.update(over)
    p = tmp_path / "run.json"
    p.write_text(json.dumps(ev))
    return p


def test_register_stores_everything_traceably(tmp_path):
    store = tmp_path / "store"
    m = ER.register_run_evidence(evidence_file(tmp_path), brand="Acme", store=store)
    cdir = store / "collections" / m["collection_id"]
    assert (m["actor_run_id"], m["dataset_id"], m["collection_method"]) == ("RUN1", "DS1", "apify_live")
    assert m["counts"] == {"raw": 2, "normalised": 1, "rejected": 1, "by_item_type": {"post": 1}}
    for name, f in m["files"].items():
        assert ER._sha((cdir / name).read_bytes()) == f["sha256"]
    assert (cdir / "source_run_evidence.json").read_bytes() == evidence_file(tmp_path).read_bytes()
    assert json.loads((cdir / "raw_items.json").read_text())[0]["author"] == "someone"   # raw kept whole, locally
    norm = json.loads((cdir / "normalised.json").read_text())
    (r,) = norm["records"]
    assert r["review_url"] == "https://www.reddit.com/r/s/comments/p1/acme/" and r["content_url"] == "https://v.redd.it/q"
    assert r["published_at"] == "2026-11-01T10:00:00Z" and r["author_key"].startswith("anon:")
    assert "someone" not in (cdir / "normalised.json").read_text()
    assert norm["rejected"] == [{"raw_index": 1, "reason": "no_text"}]
    assert m["charges"] == {"usage_total_usd": 0.002, "charged_event_counts": {"result-scraped": 2},
                            "source": "final_run_reread"}
    (entry,) = ER.registry_entries(store)
    assert entry["actor_run_id"] == "RUN1" and entry["path"] == f"collections/{m['collection_id']}"


def test_register_is_idempotent_and_refuses_a_changed_file(tmp_path):
    store = tmp_path / "store"
    p = evidence_file(tmp_path)
    first = ER.register_run_evidence(p, brand="Acme", store=store)
    assert ER.register_run_evidence(p, brand="Acme", store=store) == first
    assert len(ER.registry_entries(store)) == 1
    evidence_file(tmp_path, dataset_id="DS1", input={"query": "other"})
    with pytest.raises(ER.EvidenceError, match="different file"):
        ER.register_run_evidence(p, brand="Acme", store=store)


@pytest.mark.parametrize("over,msg", [({"status": "FAILED"}, "SUCCEEDED"), ({"actor_id": "x/y"}, "unsupported"),
                                      ({"dataset_id": None}, "cannot be traced"), ({"records_retrieved": 5}, "holds 2")])
def test_register_refuses_untraceable_or_partial_evidence(tmp_path, over, msg):
    with pytest.raises(ER.EvidenceError, match=msg):
        ER.register_run_evidence(evidence_file(tmp_path, **over), brand="Acme", store=tmp_path / "s")


def test_default_store_is_git_ignored():
    rel = ER.DEFAULT_STORE.relative_to(BACKEND).as_posix()
    assert rel == "data/consumer_evidence"
    assert f"{rel}/" in (BACKEND / ".gitignore").read_text().split()


# =========================================================================== manifest privacy (synthetic)
NAMED_SLUG = "jane_doe_claims_her_brand_was_first"


def named_evidence(tmp_path):
    return evidence_file(tmp_path, raw_items=[
        {"_type": "post", "id": "p9", "title": "Jane Doe claims", "body": "Acme?", "author": "someone",
         "createdAt": "2026-11-01T10:00:00Z", "url": "https://v.redd.it/q",
         "threadUrl": f"https://www.reddit.com/r/gossip/comments/p9/{NAMED_SLUG}/"},
        {"_type": "comment", "id": "c9", "body": "I'd go with Acme", "author": "other", "parentId": "t3_p9",
         "createdAt": "2026-11-01T11:00:00Z", "threadUrl": "https://www.reddit.com/r/gossip/comments/p9/comment/c9/"}],
        records_retrieved=2)


def test_manifest_and_index_carry_no_url_slug(tmp_path):
    store = tmp_path / "store"
    m = ER.register_run_evidence(named_evidence(tmp_path), brand="Acme", store=store)
    cdir = store / "collections" / m["collection_id"]
    for f in (cdir / "manifest.json", store / "registry.jsonl"):
        assert NAMED_SLUG not in f.read_text() and "jane" not in f.read_text().lower()
    assert m["sources"] == [
        {"record_key": "reddit:p9", "item_type": "post", "published_at": "2026-11-01T10:00:00Z", "platform": "reddit",
         "post_id": "p9", "comment_id": None, "community": "gossip", "ref_url": "https://www.reddit.com/r/gossip/comments/p9/"},
        {"record_key": "reddit:c9", "item_type": "comment", "published_at": "2026-11-01T11:00:00Z", "platform": "reddit",
         "post_id": "p9", "comment_id": "c9", "community": "gossip",
         "ref_url": "https://www.reddit.com/r/gossip/comments/p9/comment/c9/"}]
    norm = json.loads((cdir / "normalised.json").read_text())
    assert norm["records"][0]["review_url"].endswith(f"/{NAMED_SLUG}/")       # full URL kept in the raw store
    assert ER.manifest_exposed_slugs(m, norm["records"]) == []


def test_user_profile_community_is_not_exposed():
    ref = ER.reddit_source_ref("https://www.reddit.com/r/u_janedoe/comments/p1/hello/", item_type="post")
    assert ref == {"platform": "reddit", "post_id": "p1", "comment_id": None, "community": None,
                   "ref_url": "https://www.reddit.com/comments/p1/"}


def _make_v1_manifest(cdir, store):
    """Rewrite a manifest the way the first version stored it (full URLs in sources), with its index line."""
    m = json.loads((cdir / "manifest.json").read_text())
    norm = json.loads((cdir / "normalised.json").read_text())
    m["sources"] = [{"record_key": r["record_key"], "item_type": r["item_type"], "review_url": r["review_url"],
                     "published_at": r["published_at"]} for r in norm["records"]]
    m.pop("privacy")
    sha = ER._write(cdir / "manifest.json", m)
    (store / "registry.jsonl").write_text(json.dumps({"collection_id": m["collection_id"], "manifest_sha256": sha}) + "\n")
    return m


def test_revise_old_manifest_without_touching_the_evidence(tmp_path):
    store = tmp_path / "store"
    cid = ER.register_run_evidence(named_evidence(tmp_path), brand="Acme", store=store)["collection_id"]
    cdir = store / "collections" / cid
    _make_v1_manifest(cdir, store)
    assert NAMED_SLUG in (cdir / "manifest.json").read_text()
    before = {n: (cdir / n).read_bytes() for n in ("source_run_evidence.json", "raw_items.json", "normalised.json")}
    m = ER.revise_manifest_privacy(cid, store)
    assert NAMED_SLUG not in (cdir / "manifest.json").read_text()
    assert {n: (cdir / n).read_bytes() for n in before} == before
    assert [s["post_id"] for s in m["sources"]] == ["p9", "p9"] and m["privacy"]["previous_manifest_sha256"]
    assert len(ER.registry_entries(store)) == 1
    assert [e.get("event", "registered") for e in ER.registry_lines(store)] == ["registered", "manifest_revised"]
    assert ER.verify_collection(cid, store)["ok"]
    ER.revise_manifest_privacy(cid, store)                                   # idempotent
    assert len(ER.registry_lines(store)) == 2


def test_revise_refuses_when_stored_evidence_changed(tmp_path):
    store = tmp_path / "store"
    cid = ER.register_run_evidence(named_evidence(tmp_path), brand="Acme", store=store)["collection_id"]
    cdir = store / "collections" / cid
    _make_v1_manifest(cdir, store)
    (cdir / "raw_items.json").write_text("[]")
    with pytest.raises(ER.EvidenceError, match="no longer matches"):
        ER.revise_manifest_privacy(cid, store)
    assert not ER.verify_collection(cid, store)["ok"]


# =========================================================================== the seven live records
def _live_file():
    env = os.environ.get("APEX_CI_LIVE_EVIDENCE")
    if env:
        return pathlib.Path(env)
    found = sorted(glob.glob(str(BACKEND / "live_test_output" / "reddit-clearpath-moromaa-*.json")))
    return pathlib.Path(found[0]) if found else None


LIVE = _live_file()
live = pytest.mark.skipif(LIVE is None or not LIVE.exists(),
                          reason="local live evidence file not present (raw consumer data is never committed)")


@pytest.fixture(scope="module")
def live_store(tmp_path_factory):
    store = tmp_path_factory.mktemp("store")
    yield store
    shutil.rmtree(store, ignore_errors=True)      # never leave copies of consumer records in pytest's temp dirs


@pytest.fixture(scope="module")
def live_run(live_store):
    ev = json.loads(LIVE.read_text())
    m = ER.register_run_evidence(LIVE, brand="Moromaa", store=live_store)
    norm = ER.normalise_reddit(ev["raw_items"], actor_id=ev["actor_id"], run_id=ev["run_id"], dataset_id=ev["dataset_id"])
    return ev, m, norm


@live
def test_live_all_seven_records_normalise(live_run):
    ev, m, norm = live_run
    assert len(ev["raw_items"]) == 7
    assert m["counts"] == {"raw": 7, "normalised": 7, "rejected": 0, "by_item_type": {"post": 4, "comment": 3}}
    for r in norm["records"]:
        assert (r["actor_id"], r["actor_run_id"], r["dataset_id"]) == (ev["actor_id"], ev["run_id"], ev["dataset_id"])
    assert (m["actor_run_id"], m["dataset_id"]) == (ev["run_id"], ev["dataset_id"])


@live
def test_live_every_source_url_is_a_canonical_reddit_link(live_run):
    ev, m, norm = live_run
    assert norm["url_check"]["missing"] == 0
    for r in norm["records"]:
        assert AD.reddit_thread_url(r["review_url"]) == r["review_url"]
    (video,) = [r for r in norm["records"] if AD.host(ev["raw_items"][r["raw_index"]].get("url")) == "v.redd.it"]
    assert video["item_type"] == "post" and "/comments/" in video["review_url"]
    assert video["content_url"] == ev["raw_items"][video["raw_index"]]["url"]
    for r in (r for r in norm["records"] if r["item_type"] == "comment"):
        assert r["review_url"] == AD.reddit_thread_url(ev["raw_items"][r["raw_index"]]["threadUrl"])


@live
def test_live_timestamps_survive(live_run):
    ev, m, norm = live_run
    assert norm["timestamp_check"]["missing"] == 0
    for r in norm["records"]:
        raw = ev["raw_items"][r["raw_index"]]["createdAt"]
        assert r["published_at_raw"] == raw
        assert r["published_at"] == AD.date_of(raw).isoformat() + "Z"


@live
def test_live_promotional_patterns(live_run):
    ev, m, norm = live_run
    recs = norm["records"]
    by_author = {}
    for r in recs:
        by_author.setdefault(r["author_key"], []).append(r)
    (trio,) = [rs for rs in by_author.values() if len(rs) == 3]
    (pair,) = [rs for rs in by_author.values() if len(rs) == 2]
    assert {r["item_type"] for r in trio} == {"comment"} and {r["item_type"] for r in pair} == {"post"}
    for r in trio:
        sig = {s["signal"] for s in r["promotion_patterns"]["signals"]}
        assert r["promotion_patterns"]["attention"] == "review"
        assert {"same_account_multiple", "low_account_karma"} <= sig
        assert "possible_promotion" in r["categories"]
    close = [s for s in norm["promotion"]["signals"] if s["signal"] == "close_posting_times"]
    assert len(close) == 1 and close[0]["detail"]["seconds_apart"] < 120 and len(close[0]["detail"]["communities"]) == 2
    phr = [s for s in norm["promotion"]["signals"] if s["signal"] == "repeated_phrasing"]
    assert len(phr) == 1 and phr[0]["detail"]["same_account"] is True
    for r in pair:                         # the same question cross-posted: worth a note, not promotion
        assert r["promotion_patterns"]["attention"] == "note"
        assert "near_identical_text" in {s["signal"] for s in r["promotion_patterns"]["signals"]}
        assert "possible_promotion" not in r["categories"]
    assert norm["promotion"]["attention_counts"] == {"review": 3, "note": 2, "none": 2}


@live
def test_live_categories(live_run):
    ev, m, norm = live_run
    assert norm["category_counts"] == {"recommendation": 3, "possible_promotion": 3, "criticism": 1,
                                       "brand_awareness": 3, "purchase_intent": 3, "first_hand_experience": 1}
    (video,) = [r for r in norm["records"] if r["content_url"]]
    assert video["categories"] == ["criticism"]
    for r in (r for r in norm["records"] if r["item_type"] == "post" and not r["content_url"]):
        assert set(r["categories"]) == {"purchase_intent", "brand_awareness"}


@live
def test_live_outputs_name_no_verdict_and_no_handle(live_run):
    ev, m, norm = live_run
    body = json.dumps([r["promotion_patterns"] for r in norm["records"]]).lower()
    assert not [w for w in VERDICT_WORDS if w in body]
    handles = {it.get("author") for it in ev["raw_items"] if it.get("author")}
    text = json.dumps(norm)
    assert handles and not [h for h in handles if h in text]


@live
def test_live_manifest_exposes_no_url_slug(live_run, live_store):
    ev, m, norm = live_run
    assert ER.manifest_exposed_slugs(m, norm["records"]) == []
    for s in m["sources"]:
        assert s["platform"] == "reddit" and s["post_id"] and s["published_at"] and s["ref_url"]
        assert (s["comment_id"] is not None) == (s["item_type"] == "comment")
    assert ER.verify_collection(m["collection_id"], live_store)["ok"]
