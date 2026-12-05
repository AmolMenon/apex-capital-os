"""Consumer intelligence: every automated connector, run end to end through the runner
and the common pipeline against synthetic mock servers that emulate each provider's
documented response format. Proves our code, not the live platforms (nothing here
reaches a real host: the socket guard fails any non-loopback connection)."""
from datetime import timedelta

import pytest

import db.models as m
from agent_runtime.common import utcnow
from consumer_intel.runner import RunRefused, run_due, run_subscription
from tests.conftest import TestingSessionLocal
from tests.support.ci_mock import (BRAND_A, BRAND_B, MockServer, check_capabilities, json_ok, make_company,
                                   make_subscription, make_workspace, socket_guard)

NOSLEEP = {"sleep": lambda s: None}


@pytest.fixture
def env(clean_db):
    with socket_guard() as attempts, MockServer() as srv:
        s = TestingSessionLocal()
        ws = make_workspace(s)
        a = make_company(s, ws, "Zentora (synthetic)", "zentora", BRAND_A)
        b = make_company(s, ws, "Plumora (synthetic)", "plumora", BRAND_B)
        yield s, srv, a, b
        s.close()
    assert not attempts, attempts


def items(s, company, **kw):
    s.expire_all()
    return s.query(m.CIItem).filter_by(company_id=company.id, **kw).order_by(m.CIItem.id).all()


def health(s, sub):
    s.expire_all()
    return s.query(m.CISourceHealth).filter_by(subscription_id=sub.id).order_by(m.CISourceHealth.id.desc()).first()


def run(sub):
    return run_subscription(TestingSessionLocal, sub.id, **NOSLEEP)


# ------------------------------------------------------------------ YouTube
def youtube_routes(srv, *, drift=False):
    srv.route("/channels", json_ok({"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]}))
    srv.route("/playlistItems", lambda r: json_ok(
        {"items": [{"contentDetails": {"videoId": "v1"}}], "nextPageToken": "p2"} if not r["query"].get("pageToken")
        else {"items": [{"contentDetails": {"videoId": "v2"}}]}))
    video = lambda vid, title: {"id": vid, "snippet": {"title": title, "description": "", "channelTitle": "Zentora",  # noqa: E731
                                                       "publishedAt": "2026-03-01T10:00:00Z"},
                                "statistics": {"viewCount": "100", "likeCount": "9", "commentCount": "4"}}
    srv.route("/videos", json_ok({"items": [{"id": "v1"}]} if drift else
                                 {"items": [video("v1", "Zentora Crunch unboxing"), video("v2", "Factory tour")]}))

    def threads(r):
        if r["query"]["videoId"] == "v1":
            return json_ok({"items": [{"snippet": {"totalReplyCount": 3, "topLevelComment": {"id": "t1", "snippet": {
                "textOriginal": "Is this vegan?", "authorDisplayName": "viewer1", "likeCount": 2,
                "publishedAt": "2026-03-01T11:00:00Z"}}}, "replies": {"comments": [
                {"id": "t1.r1", "snippet": {"textOriginal": "yes", "authorDisplayName": "zentora"}}]}}]})
        return json_ok({"items": [{"snippet": {"totalReplyCount": 0, "topLevelComment": {"id": "t9", "snippet": {
            "textOriginal": "nice factory", "authorDisplayName": "viewer9"}}}}]})
    srv.route("/commentThreads", threads)
    srv.route("/comments", lambda r: json_ok(
        {"items": [{"id": "t1.r1", "snippet": {"textOriginal": "yes"}}, {"id": "t1.r2", "snippet": {
            "textOriginal": "thanks!"}}], "nextPageToken": "c2"} if not r["query"].get("pageToken") else
        {"items": [{"id": "t1.r3", "snippet": {"textOriginal": "great"}}]}))


def test_youtube_videos_comments_and_all_replies(env, monkeypatch):
    s, srv, a, _ = env
    youtube_routes(srv)
    monkeypatch.setenv("CI_SECRET_YT", "synthetic-yt-key")
    sub = make_subscription(s, a, "youtube_data_api", {"api_base": srv.base, "channel_id": "UC1"},
                            secret_ref="CI_SECRET_YT")
    out = run(sub)
    assert out["status"] == "succeeded" and out["error"] is None
    got = {(i.item_type, i.external_id) for i in items(s, a)}
    # v1 matches "Zentora"; its comment thread and ALL 3 replies are kept (thread context);
    # v2 and its comments do not mention the company and are not stored.
    assert got == {("post", "yt:video:v1"), ("comment", "yt:comment:t1"), ("reply", "yt:comment:t1.r1"),
                   ("reply", "yt:comment:t1.r2"), ("reply", "yt:comment:t1.r3")}
    check_capabilities("youtube_data_api", {t for t, _ in got})
    replies = items(s, a, item_type="reply")
    assert all(r.parent_external_id == "yt:comment:t1" and r.relevance == "thread_context" for r in replies)
    assert srv.requests_to("/videos")[0]["query"]["key"] == "synthetic-yt-key"
    # the key never reaches stored provenance or health records
    h = health(s, sub)
    assert "synthetic-yt-key" not in str(h.detail) and h.status == "healthy"


def test_youtube_quota_budget_stops_and_is_reported(env, monkeypatch):
    s, srv, a, _ = env
    youtube_routes(srv)
    monkeypatch.setenv("CI_SECRET_YT", "k")
    sub = make_subscription(s, a, "youtube_data_api", {"api_base": srv.base, "channel_id": "UC1",
                                                       "quota_budget_units": 4}, secret_ref="CI_SECRET_YT")
    out = run(sub)
    assert out["gaps"].get("quota_budget_reached") == 1
    assert health(s, sub).status == "degraded"


def test_schema_drift_is_a_contract_violation_not_silent_success(env, monkeypatch):
    s, srv, a, _ = env
    youtube_routes(srv, drift=True)
    monkeypatch.setenv("CI_SECRET_YT", "k")
    sub = make_subscription(s, a, "youtube_data_api", {"api_base": srv.base, "video_ids": ["v1"]},
                            secret_ref="CI_SECRET_YT")
    out = run(sub)
    assert out["error"] == "contract_violation" and out["status"] == "failed"
    assert health(s, sub).status == "broken"


# ------------------------------------------------------------------ Reddit
def reddit_routes(srv, token_status=200):
    srv.route("/api/v1/access_token", (token_status, {}, {"access_token": "T"}), method="POST")
    srv.route("/search", lambda r: json_ok({"data": {"after": "t3_loop", "children": [{"data": {
        "name": "t3_p1", "id": "p1", "title": "Zentora crunch thoughts?", "selftext": "worth it?",
        "author": "redditor1", "permalink": "/r/snacks/comments/p1/zentora/", "created_utc": 1772359200,
        "score": 12, "num_comments": 3}}]}}))
    srv.route("/comments/p1", json_ok([{"data": {}}, {"data": {"children": [{"kind": "t1", "data": {
        "name": "t1_c1", "body": "better than kalvex", "author": "redditor2", "permalink": "/r/snacks/c1",
        "replies": {"data": {"children": [
            {"kind": "t1", "data": {"name": "t1_c2", "body": "agreed", "author": "redditor3", "replies": ""}},
            {"kind": "more", "data": {"children": ["c3", "c4"]}}]}}}}]}}]))


def test_reddit_posts_comment_tree_and_honest_gaps(env, monkeypatch):
    s, srv, a, _ = env
    reddit_routes(srv)
    monkeypatch.setenv("CI_SECRET_REDDIT", "client:secret")
    sub = make_subscription(s, a, "reddit_data_api", {"api_base": srv.base, "query": "zentora",
                                                      "token_url": srv.base + "/api/v1/access_token"},
                            secret_ref="CI_SECRET_REDDIT")
    out = run(sub)
    assert out["error"] is None
    assert [(i.item_type, i.external_id) for i in items(s, a)] == [
        ("post", "reddit:t3_p1"), ("comment", "reddit:t1_c1"), ("reply", "reddit:t1_c2")]
    check_capabilities("reddit_data_api", {i.item_type for i in items(s, a)})
    assert out["gaps"]["collapsed_replies_not_fetched"] == 2          # 'more' is reported, not followed
    assert out["gaps"]["pagination_loop_detected"] == 1               # repeated cursor stops the loop
    tok_req = srv.requests_to("/api/v1/access_token")[0]
    assert tok_req["headers"]["authorization"].startswith("Basic ")
    assert srv.requests_to("/search")[0]["headers"]["authorization"] == "Bearer T"
    assert all(i.author_key and "redditor" not in i.author_key for i in items(s, a))


def test_reddit_access_denied_is_blocked_access(env, monkeypatch):
    s, srv, a, _ = env
    reddit_routes(srv, token_status=401)
    monkeypatch.setenv("CI_SECRET_REDDIT", "client:secret")
    sub = make_subscription(s, a, "reddit_data_api", {"api_base": srv.base, "query": "zentora",
                                                      "token_url": srv.base + "/api/v1/access_token"},
                            secret_ref="CI_SECRET_REDDIT")
    out = run(sub)
    assert out["error"] == "access_denied" and health(s, sub).status == "blocked_access"


# ------------------------------------------------------------------ Bluesky, Mastodon, Hacker News
def test_bluesky_search_and_threads_per_company_matching(env):
    s, srv, a, b = env
    root = "at://did:plc:x/app.bsky.feed.post/r1"
    srv.route("/xrpc/app.bsky.feed.searchPosts", json_ok({"posts": [
        {"uri": root, "author": {"handle": "ann.test"}, "record": {"text": "Plumora Glow Serum is lovely",
                                                                    "createdAt": "2026-03-01T10:00:00Z"},
         "replyCount": 1, "likeCount": 5},
        {"uri": "at://did:plc:y/app.bsky.feed.post/r9", "author": {"handle": "bo.test"},
         "record": {"text": "Zentora snacks"}, "replyCount": 0}]}))
    srv.route("/xrpc/app.bsky.feed.getPostThread", json_ok({"thread": {"replies": [
        {"post": {"uri": "at://did:plc:z/app.bsky.feed.post/r2", "author": {"handle": "cy.test"},
                  "record": {"text": "agreed, my skin loves it"}}, "replies": [
            {"post": {"uri": "at://did:plc:w/app.bsky.feed.post/r3", "author": {"handle": "di.test"},
                      "record": {"text": "same here"}}, "replies": []}]}, {"notFound": True}]}}))
    sub = make_subscription(s, b, "bluesky_public_api", {"api_base": srv.base, "queries": ["plumora"]})
    out = run(sub)
    assert [(i.item_type, i.text) for i in items(s, b)] == [("post", "Plumora Glow Serum is lovely"),
                                                            ("comment", "agreed, my skin loves it"),
                                                            ("reply", "same here")]
    check_capabilities("bluesky_public_api", {i.item_type for i in items(s, b)})
    assert out["gaps"] == {"blocked_or_missing_reply": 1}
    assert items(s, a) == []                                          # company A's data is untouched


def test_mastodon_tag_timeline_with_context(env):
    s, srv, a, _ = env
    srv.route("/api/v1/timelines/tag/ZentoraCrunch", json_ok([{"id": "1", "url": f"{srv.base}/@a/1",
                                                               "content": "<p>#ZentoraCrunch yum</p>",
                                                               "account": {"acct": "a"}, "replies_count": 1}]))
    srv.route("/api/v1/statuses/1/context", json_ok({"descendants": [
        {"id": "2", "in_reply_to_id": "1", "url": f"{srv.base}/@b/2", "content": "<p>same</p>",
         "account": {"acct": "b"}},
        {"id": "3", "in_reply_to_id": "2", "url": f"{srv.base}/@c/3", "content": "<p>agreed</p>",
         "account": {"acct": "c@other.example.test"}}]}))
    sub = make_subscription(s, a, "mastodon_api", {"instance": srv.base, "hashtags": ["#ZentoraCrunch"]})
    run(sub)
    assert [(i.item_type, i.text) for i in items(s, a)] == [("post", "#ZentoraCrunch yum"), ("comment", "same"),
                                                            ("reply", "agreed")]
    check_capabilities("mastodon_api", {i.item_type for i in items(s, a)})


def test_hackernews_stories_and_comments(env):
    s, srv, a, _ = env
    srv.route("/api/v1/search_by_date", json_ok({"nbPages": 1, "hits": [
        {"objectID": "100", "_tags": ["story"], "title": "Zentora raises seed round", "author": "pg1",
         "created_at": "2026-03-01T10:00:00Z", "points": 10},
        {"objectID": "101", "_tags": ["comment"], "comment_text": "<p>Zentora tastes fine</p>", "parent_id": 100,
         "story_id": 100, "author": "hn2"},
        {"objectID": "103", "_tags": ["comment"], "comment_text": "<p>zentora? meh</p>", "parent_id": 102,
         "story_id": 100, "author": "hn4"}]}))
    sub = make_subscription(s, a, "hackernews_api", {"api_base": srv.base, "queries": ["zentora"]})
    run(sub)
    got = items(s, a)
    assert [(i.item_type, i.parent_external_id) for i in got] == [("post", None), ("comment", "hn:100"),
                                                                 ("reply", "hn:102")]
    check_capabilities("hackernews_api", {i.item_type for i in got})
    # Thread coverage is partial by design: only search hits are collected. Comment 102 (the parent
    # of 103, which does not mention the company) is never fetched, and no item/thread endpoint is called.
    assert {r["path"] for r in srv.log} == {"/api/v1/search_by_date"}
    assert "hn:102" not in {i.external_id for i in got}


# ------------------------------------------------------------------ reviews and owned channels
def test_apple_reviews_recent_only_gap(env):
    s, srv, a, _ = env
    srv.route("/in/rss/customerreviews/page=1/id=123/sortby=mostrecent/json", json_ok({"feed": {"entry": [
        {"id": {"label": "app"}, "im:name": {"label": "Zentora"}},
        {"id": {"label": "rv1"}, "im:rating": {"label": "4"}, "title": {"label": "Good"},
         "content": {"label": "Easy ordering"}, "author": {"name": {"label": "buyer"}},
         "updated": {"label": "2026-03-01T10:00:00-07:00"}}]}}))
    srv.route("/in/rss/customerreviews/page=2/id=123/sortby=mostrecent/json", json_ok({"feed": {}}))
    sub = make_subscription(s, a, "apple_app_store_reviews", {"api_base": srv.base, "app_id": "123"})
    out = run(sub)
    (rv,) = items(s, a)
    assert rv.item_type == "review" and rv.engagement == {"rating": 4} and rv.relevance == "subscription"
    check_capabilities("apple_app_store_reviews", {rv.item_type})
    assert out["gaps"] == {"recent_reviews_only": 1}


def test_meta_owned_instagram_comments_and_replies(env, monkeypatch):
    s, srv, a, _ = env
    monkeypatch.setenv("CI_SECRET_META", "synthetic-page-token")
    srv.route("/IG1/media", lambda r: json_ok(
        {"data": [{"id": "m1", "caption": "New flavour!", "permalink": "https://www.instagram.com/p/m1/"}],
         "paging": {"next": f"{srv.base}/IG1/media?after=x"}} if not r["query"].get("after") else
        {"data": [{"id": "m2", "caption": "Weekend", "permalink": "https://www.instagram.com/p/m2/"}]}))
    srv.route("/m1/comments", json_ok({"data": [{"id": "c1", "text": "want it", "username": "fan",
                                                 "replies": {"data": [{"id": "r1", "text": "dm us"}]}}]}))
    srv.route("/m2/comments", json_ok({"data": []}))
    sub = make_subscription(s, a, "meta_graph_owned", {"api_base": srv.base, "instagram_user_id": "IG1"},
                            secret_ref="CI_SECRET_META")
    run(sub)
    assert [(i.item_type, i.external_id) for i in items(s, a)] == [
        ("post", "instagram:m1"), ("comment", "instagram:c1"), ("reply", "instagram:r1"), ("post", "instagram:m2")]
    check_capabilities("meta_graph_owned", {i.item_type for i in items(s, a)})
    assert srv.requests_to("/IG1/media")[0]["headers"]["authorization"] == "Bearer synthetic-page-token"


def test_google_business_profile_and_play_owned_reviews_with_owner_replies(env, monkeypatch):
    s, srv, a, _ = env
    monkeypatch.setenv("CI_SECRET_G", "tok")
    srv.route("/accounts/1/locations/2/reviews", json_ok({"reviews": [
        {"reviewId": "g1", "comment": "Fresh stock", "starRating": "FIVE", "reviewer": {"displayName": "p"},
         "reviewReply": {"comment": "Thank you"}}]}))
    srv.route("/applications/com.zentora.app/reviews", json_ok({"reviews": [
        {"reviewId": "a1", "authorName": "u", "comments": [
            {"userComment": {"text": "App crashes", "starRating": 2, "lastModified": {"seconds": "1772359200"}}},
            {"developerComment": {"text": "Fixed in 2.1"}}]}]}))
    gbp = make_subscription(s, a, "google_business_profile_owned",
                            {"api_base": srv.base, "locations": ["accounts/1/locations/2"]}, secret_ref="CI_SECRET_G")
    play = make_subscription(s, a, "google_play_developer_owned",
                             {"api_base": srv.base, "package_name": "com.zentora.app"}, secret_ref="CI_SECRET_G")
    run(gbp)
    run(play)
    got = [(i.platform, i.item_type, i.text) for i in items(s, a)]
    assert got == [("google_reviews", "review", "Fresh stock"), ("google_reviews", "reply", "Thank you"),
                   ("google_play", "review", "App crashes"), ("google_play", "reply", "Fixed in 2.1")]
    check_capabilities("google_business_profile_owned", {"review", "reply"})
    check_capabilities("google_play_developer_owned", {"review", "reply"})


# ------------------------------------------------------------------ alerts feeds and cross-source dedup
def test_google_alerts_feed_then_reddit_api_links_duplicates(env, monkeypatch):
    s, srv, a, _ = env
    feed = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><id>ga-1</id><title>Zentora crunch thoughts?</title>
<link href="https://www.google.com/url?url=https://www.reddit.com/r/snacks/comments/p1/zentora/%3Futm_source%3Dga"/>
<content>worth it?</content><updated>2026-03-01T10:00:00Z</updated></entry></feed>"""
    srv.route("/alerts/feeds/1/2", (200, {"Content-Type": "application/atom+xml"}, feed))
    ga = make_subscription(s, a, "google_alerts", {"feed_url": srv.base + "/alerts/feeds/1/2"})
    assert run(ga)["collected"] == 1
    reddit_routes(srv)
    monkeypatch.setenv("CI_SECRET_REDDIT", "c:s")
    rd = make_subscription(s, a, "reddit_data_api", {"api_base": srv.base, "query": "zentora",
                                                     "token_url": srv.base + "/api/v1/access_token"},
                           secret_ref="CI_SECRET_REDDIT")
    run(rd)
    alert = items(s, a, source_id="google_alerts")[0]
    post = [i for i in items(s, a, source_id="reddit_data_api") if i.item_type == "post"][0]
    assert alert.item_type == "alert_hit" and alert.platform == "reddit"
    check_capabilities("google_alerts", {alert.item_type})
    assert post.duplicate_of_id == alert.id              # linked, not deleted: both provenances kept


def test_rerun_is_idempotent(env):
    s, srv, a, _ = env
    srv.route("/api/v1/search_by_date", json_ok({"nbPages": 1, "hits": [
        {"objectID": "100", "_tags": ["story"], "title": "Zentora news", "author": "x"}]}))
    sub = make_subscription(s, a, "hackernews_api", {"api_base": srv.base, "queries": ["zentora"]})
    run(sub)
    second = run(sub)
    assert second["collected"] == 0 and len(items(s, a)) == 1


# ------------------------------------------------------------------ refusals
def test_default_external_host_blocked_without_any_network(env):
    s, _, a, _ = env
    sub = make_subscription(s, a, "hackernews_api", {"queries": ["zentora"]})
    out = run(sub)
    assert out["error"] == "live_collection_disabled" and out["status"] == "blocked"
    assert health(s, sub).status == "blocked_policy"


def test_unapproved_manual_only_and_bad_hosts_refused(env, monkeypatch):
    s, srv, a, _ = env
    with pytest.raises(RunRefused):
        run(make_subscription(s, a, "hackernews_api", {"api_base": srv.base}, status="pending_approval"))
    with pytest.raises(RunRefused):
        run(make_subscription(s, a, "social_searcher", {}, mode="manual"))
    out = run(make_subscription(s, a, "rss_feed", {"feed_url": "https://blog.example.test/feed"}))
    assert out["error"] == "config_host_not_allowed"
    out = run(make_subscription(s, a, "hackernews_api", {"api_base": "https://attacker.example.test"}))
    assert out["error"] == "config_host_not_allowed"
    monkeypatch.setenv("DATABASE_URL_COPY", "x")
    out = run(make_subscription(s, a, "youtube_data_api", {"api_base": srv.base}, secret_ref="DATABASE_URL_COPY"))
    assert out["error"] == "invalid_secret_ref"
    out = run(make_subscription(s, a, "youtube_data_api", {"api_base": srv.base}, secret_ref="CI_SECRET_MISSING"))
    assert out["error"] == "secret_not_configured"


def test_run_due_runs_only_active_due_subscriptions_once(env):
    s, srv, a, _ = env
    srv.route("/api/v1/search_by_date", json_ok({"nbPages": 1, "hits": []}))
    due = make_subscription(s, a, "hackernews_api", {"api_base": srv.base, "queries": ["zentora"]}, status="active")
    later = make_subscription(s, a, "hackernews_api", {"api_base": srv.base, "queries": ["x"]}, status="active")
    approved = make_subscription(s, a, "hackernews_api", {"api_base": srv.base, "queries": ["y"]})
    for sub, when in ((due, -5), (later, 60), (approved, -5)):
        sub.next_run_at, sub.interval_minutes = utcnow() + timedelta(minutes=when), 60
    s.commit()
    assert len(run_due(TestingSessionLocal, **NOSLEEP)) == 1
    assert run_due(TestingSessionLocal, **NOSLEEP) == []
    s.expire_all()
    assert s.get(m.CISubscription, due.id).next_run_at > utcnow() + timedelta(minutes=50)


def test_talkwalker_and_generic_rss_feeds(env):
    s, srv, a, _ = env
    rss = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><guid>tw-1</guid><title>Zentora in the news</title><link>https://news.example.test/z1</link>
<description>Zentora crunch launch</description></item></channel></rss>"""
    srv.route("/feed", (200, {"Content-Type": "application/rss+xml"}, rss))
    for sid in ("talkwalker_alerts", "rss_feed"):
        out = run(make_subscription(s, a, sid, {"feed_url": srv.base + "/feed"}))
        assert out["error"] is None and out["gaps"] == {"discovery_only_no_conversation": 1}
        got = items(s, a, source_id=sid)
        assert [i.item_type for i in got] == ["alert_hit"]
        check_capabilities(sid, {i.item_type for i in got})


def test_config_loopback_hosts_refused_outside_dev_and_test(env, monkeypatch):
    from core.config import settings
    s, srv, a, _ = env
    monkeypatch.setattr(settings, "APP_ENV", "staging")
    monkeypatch.setattr(settings, "CI_AUTHOR_HMAC_KEY", "k" * 40)
    for cfg in ({"api_base": srv.base, "queries": ["zentora"]}, {"api_base": "http://localhost:9/"},
                {"api_base": "http://[::1]:9/"}):
        out = run(make_subscription(s, a, "hackernews_api", cfg))
        assert out["error"] == "internal_destination", cfg
    assert srv.log == []


def test_secrets_never_reach_logs_errors_or_stored_provenance(env, monkeypatch, caplog):
    import logging
    s, srv, a, _ = env
    token = "EAAGsyntheticPageToken0000000000000"
    monkeypatch.setenv("CI_SECRET_META", token)
    srv.route("/IG1/media", json_ok({"data": [{"id": "m1", "caption": "Zentora drop",
                                                 "permalink": f"https://www.instagram.com/p/m1/?access_token={token}&igsh=1"}],
                                       "paging": {"next": f"{srv.base}/IG1/media?after=x&access_token={token}"}}))
    srv.route("/m1/comments", (500, {}, {"error": f"upstream echoed {token}"}))
    caplog.set_level(logging.DEBUG)
    sub = make_subscription(s, a, "meta_graph_owned", {"api_base": srv.base, "instagram_user_id": "IG1"},
                            secret_ref="CI_SECRET_META")
    out = run(sub)
    assert out["error"] == "http_error"
    stored = items(s, a)
    assert stored[0].url == "https://www.instagram.com/p/m1/?igsh=1"            # access_token stripped
    s.expire_all()
    rows = [str(r.detail) for r in s.query(m.CISourceHealth).filter_by(subscription_id=sub.id)]
    rows += [str(b.error_codes) for b in s.query(m.CIBatch).filter_by(subscription_id=sub.id)]
    rows += [str(e.detail) for e in s.query(m.CIEvent).all()]
    rows += [f"{i.url} {i.external_id} {i.engagement}" for i in stored]
    for blob in rows + [caplog.text, str(out)]:
        assert token not in blob
