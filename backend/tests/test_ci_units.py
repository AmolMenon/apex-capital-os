"""Consumer intelligence: pure parsing, matching and policy logic (no network, no DB).
All inputs are synthetic."""
from datetime import datetime

import pytest

from consumer_intel import catalog
from consumer_intel.connectors.base import parse_time
from consumer_intel.connectors.email_alerts import EmailRejected, parse_alert_email
from consumer_intel.connectors.feeds import UnsafeXML, parse_feed, platform_for, unwrap_redirect
from consumer_intel.connectors.imports import ImportRejected, read_import
from consumer_intel.pipeline import TermMatcher, author_key, canonical_url, normalize
from consumer_intel.web.extract import ExtractionInvalid, extract_items, follow_links, validate_extraction
from db.models import CITerm

pytestmark = pytest.mark.unit


# ------------------------------------------------------------------ catalog honesty
def test_capability_manifest_never_overstates():
    m = catalog.manifest()
    levels = set(m["evidence_levels"])
    for s in m["sources"]:
        assert set(s["capabilities"]) == set(catalog.CAPABILITIES), s["id"]
        for cap, c in s["capabilities"].items():
            assert c["evidence"] in levels
            assert c["evidence"] != "live_verified", "nothing has been verified live"
            if c["support"] == "no":
                assert c["evidence"] in ("unsupported", "unverified", "documented"), (s["id"], cap)
    # comment support is declared separately and is not implied by post support
    by_id = {s["id"]: s for s in m["sources"]}
    for sid in ("google_alerts", "talkwalker_alerts", "f5bot", "social_searcher"):
        assert by_id[sid]["discovery_only"] is True
        assert by_id[sid]["capabilities"]["posts"]["support"] != "no"
    assert by_id["social_searcher"]["automated"] is False
    assert "reddit_commercial_or_research_approval" in by_id["reddit_data_api"]["requires"]


def test_unsupported_platforms_are_explicit_gaps():
    gaps = {g["platform"] for g in catalog.manifest()["gaps"]}
    for p in ("instagram_third_party", "x_twitter", "tiktok", "linkedin", "amazon_reviews", "flipkart_reviews"):
        assert p in gaps


def test_no_source_requires_payment_or_proxies():
    for s in catalog.SOURCES.values():
        text = " ".join([*s.requires, *s.limitations]).lower()
        assert "proxy" not in text or "no " in text
        assert "paid" not in " ".join(s.requires)


# ------------------------------------------------------------------ matching
def _terms(**kinds):
    out = []
    for kind, values in kinds.items():
        for v in values:
            out.append(CITerm(kind=kind, value=v, normalized=normalize(v), active=True))
    return out


def test_term_matching_word_boundaries_misspellings_hashtags_and_excludes():
    tm = TermMatcher(_terms(brand=["Zentora"], misspelling=["Zentorra"], hashtag=["#ZentoraCrunch"],
                            competitor=["Kalvex"], exclude=["zentora mining"]))
    hits, ex = tm.match("Tried ZENTORA today, better than kalvex")
    assert {h["kind"] for h in hits} == {"brand", "competitor"} and not ex
    assert tm.match("zentoraland is a place")[0] == []                     # no substring matches
    assert tm.match("zentorra crunch is good")[0][0]["kind"] == "misspelling"
    assert tm.match("love it #ZentoraCrunch")[0][0]["kind"] == "hashtag"
    assert tm.match("Zentora Mining shares fell") == ([], True)            # exclude vetoes
    assert tm.match("Zentóra bahut accha hai yaar")[0][0]["kind"] == "brand"  # diacritics + Hinglish context


def test_inactive_terms_do_not_match():
    t = _terms(brand=["Plumora"])
    t[0].active = False
    assert TermMatcher(t).match("Plumora")[0] == []


def test_author_pseudonyms_are_keyed_per_workspace():
    a1, a2 = author_key(1, "reddit", "SomeUser"), author_key(2, "reddit", "SomeUser")
    assert a1 and a1 != a2 and "someuser" not in a1.lower()
    assert author_key(1, "reddit", " someuser ") == a1
    assert author_key(1, "youtube", "SomeUser") != a1
    assert author_key(1, "reddit", None) is None


def test_canonical_url_strips_tracking_and_host_variants():
    assert canonical_url("https://www.example.test/a/?utm_source=x&id=3&fbclid=9") == "https://example.test/a?id=3"
    assert canonical_url("http://m.example.test/a") == "https://example.test/a"
    assert canonical_url("javascript:alert(1)") is None


def test_parse_time_formats():
    assert parse_time("2026-03-01T10:00:00Z") == datetime(2026, 3, 1, 10, 0)
    assert parse_time("Sun, 01 Mar 2026 10:00:00 +0530") == datetime(2026, 3, 1, 4, 30)
    assert parse_time(1772359200) == datetime(2026, 3, 1, 10, 0)
    assert parse_time("not a date") is None


# ------------------------------------------------------------------ feeds
GOOGLE_ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Google Alert - Zentora</title>
<entry><id>tag:google.com,2013:googlealerts/feed:111</id><title type="html">&lt;b&gt;Zentora&lt;/b&gt; launches millet snack</title>
<link href="https://www.google.com/url?rct=j&amp;sa=t&amp;url=https://news.example.test/zentora-launch&amp;ct=ga"/>
<published>2026-03-01T10:00:00Z</published><content type="html">New &lt;b&gt;Zentora&lt;/b&gt; Crunch reviewed</content></entry>
<entry><id>tag:google.com,2013:googlealerts/feed:112</id><title>Thread</title>
<link href="https://www.google.com/url?url=https://www.reddit.com/r/snacks/comments/abc/zentora/"/>
<updated>2026-03-02T10:00:00Z</updated><content>zentora on reddit</content></entry></feed>"""

TALKWALKER_RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Talkwalker Alerts: Plumora</title>
<item><guid>tw-1</guid><title>Plumora Glow Serum review</title><link>https://blog.example.test/plumora</link>
<description>&lt;p&gt;Honest Plumora review&lt;/p&gt;</description><pubDate>Mon, 02 Mar 2026 08:00:00 GMT</pubDate></item>
</channel></rss>"""


def test_google_alerts_atom_is_parsed_and_redirects_unwrapped():
    entries = parse_feed(GOOGLE_ATOM)
    assert [e["title"] for e in entries][0] == "Zentora launches millet snack"
    assert unwrap_redirect(entries[0]["url"]) == "https://news.example.test/zentora-launch"
    assert platform_for(unwrap_redirect(entries[1]["url"])) == "reddit"


def test_talkwalker_rss_is_parsed():
    (e,) = parse_feed(TALKWALKER_RSS)
    assert e["id"] == "tw-1" and e["text"] == "Honest Plumora review"


def test_xml_with_doctype_or_entities_is_refused():
    with pytest.raises(UnsafeXML):
        parse_feed(b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x "y">]><rss>&x;</rss>')


def test_unwrap_ignores_non_google_and_non_http_targets():
    assert unwrap_redirect("https://evil.test/url?url=https://x.test") == "https://evil.test/url?url=https://x.test"
    assert unwrap_redirect("https://www.google.com/url?url=javascript:alert(1)").startswith("https://www.google.com")


# ------------------------------------------------------------------ alert emails (synthetic layouts)
def _eml(sender, html=None, text=None, subject="Alert", msgid="<m1@test>"):
    parts = [f"From: Alerts <{sender}>", "To: alerts@fund.example.test", f"Subject: {subject}",
             "Date: Mon, 02 Mar 2026 08:00:00 +0000", f"Message-ID: {msgid}", "MIME-Version: 1.0"]
    if html is not None:
        parts += ["Content-Type: text/html; charset=utf-8", "", html]
    else:
        parts += ["Content-Type: text/plain; charset=utf-8", "", text]
    return "\r\n".join(parts).encode()


def test_google_alert_email_links_extracted_service_links_dropped():
    html = ('<a href="https://www.google.com/url?url=https://news.example.test/zentora">Zentora wins award</a>'
            '<a href="https://www.google.com/alerts/remove?s=1">Unsubscribe</a>'
            '<a href="https://www.google.com/alerts?source=alertsmail">See more results</a>')
    src, items = parse_alert_email(_eml("googlealerts-noreply@google.com", html=html))
    assert src == "google_alerts"
    assert [(i.url, i.title, i.item_type) for i in items] == [
        ("https://news.example.test/zentora", "Zentora wins award", "alert_hit")]


def test_f5bot_plain_text_email_with_reddit_comment():
    text = ("Reddit Comments (/r/snacks/): 'Zentora crunch'\n"
            "https://www.reddit.com/r/snacks/comments/abc123/snack_thread/def456/\n"
            "...honestly zentora crunch is better than kalvex...\n\n"
            "Unsubscribe: https://f5bot.com/unsubscribe?x=1\n")
    src, items = parse_alert_email(_eml("admin@f5bot.com", text=text))
    assert src == "f5bot"
    (it,) = items
    assert it.platform == "reddit" and it.item_type == "comment"
    assert "kalvex" in it.text


def test_talkwalker_and_social_searcher_senders_recognised():
    assert parse_alert_email(_eml("alerts@talkwalker.com", html='<a href="https://x.example.test/a">A</a>'))[0] \
        == "talkwalker_alerts"
    assert parse_alert_email(_eml("noreply@social-searcher.com", html='<a href="https://y.example.test">B</a>'))[0] \
        == "social_searcher"


def test_email_rejections():
    with pytest.raises(EmailRejected) as e:
        parse_alert_email(_eml("someone@unknown.test", text="https://a.test"))
    assert e.value.code == "unknown_sender"
    with pytest.raises(EmailRejected) as e:
        parse_alert_email(_eml("admin@f5bot.com", text="x"), expected_source="google_alerts")
    assert e.value.code == "sender_mismatch"
    with pytest.raises(EmailRejected) as e:
        parse_alert_email(b"x" * (2 * 1024 * 1024 + 1))
    assert e.value.code == "email_too_large"


def test_email_external_ids_are_stable_per_message():
    eml = _eml("admin@f5bot.com", text="https://news.example.test/a\nZentora mention\n")
    assert parse_alert_email(eml)[1][0].external_id == parse_alert_email(eml)[1][0].external_id


# ------------------------------------------------------------------ manual import
def test_csv_import_generic_and_problems():
    csv_data = ("external_id,url,text,author,published_at,platform,item_type,likes\n"
                "1,https://forum.example.test/t/1,Zentora is great,u1,2026-03-01T00:00:00Z,forum,post,4\n"
                "2,,,u2,,,comment,\n"
                "3,,Zentora reply,u3,,forum,weird,\n").encode()
    items, info = read_import(csv_data, "csv")
    assert info["rows"] == 3 and info["problems"] == {"row_without_content": 1, "unknown_item_type_defaulted": 1}
    assert items[0].engagement == {"likes": 4} and items[0].platform == "forum"
    assert items[1].item_type == "post"


def test_json_import_social_searcher_preset_and_explicit_mapping():
    data = b'{"items": [{"postid": "p1", "link": "https://www.reddit.com/r/x/comments/1/", "content": "Plumora",' \
           b' "user": "a", "posted": "2026-03-01", "network": "Reddit"}]}'
    items, info = read_import(data, "json", preset="social_searcher")
    assert items[0].platform == "reddit" and items[0].external_id == "p1"
    data2 = b'[{"Body": "Plumora glow", "Link": "https://blog.example.test/p"}]'
    items2, _ = read_import(data2, "json", mapping={"text": "Body", "url": "Link"})
    assert items2[0].text == "Plumora glow" and items2[0].platform == "web"


def test_import_rejections():
    with pytest.raises(ImportRejected):
        read_import(b"{}", "xml")
    with pytest.raises(ImportRejected):
        read_import(b'"just a string"', "json")


# ------------------------------------------------------------------ extraction
EXTRACTION = {"start_urls": ["http://127.0.0.1:9/t/zentora"], "item_selector": "article.post",
              "fields": {"external_id": "::attr(id)", "title": "h2::text", "text": ".body ::text",
                         "author": ".author::text", "published_at": "time::attr(datetime)"},
              "children": {"selector": ".comment", "item_type": "comment",
                           "fields": {"external_id": "::attr(id)", "text": ".c-body::text",
                                      "author": ".c-author::text"}},
              "follow": {"selector": "a.next::attr(href)", "pattern": r"^/t/zentora\?page=\d+$"}}
PAGE = """<html><body><article class="post" id="p1"><h2>Zentora review</h2><span class="author">ann</span>
<time datetime="2026-03-01T10:00:00Z"></time><div class="body"><p>Zentora crunch is <b>great</b></p></div>
<div class="comment" id="c1"><span class="c-author">bo</span><span class="c-body">Agree, zentora rocks</span></div>
</article><a class="next" href="/t/zentora?page=2">next</a><a class="next" href="http://elsewhere.test/t/zentora?page=3">x</a>
</body></html>"""


def test_extraction_posts_comments_and_same_host_follow_only():
    validate_extraction(EXTRACTION)
    items = extract_items(PAGE, "http://127.0.0.1:9/t/zentora", EXTRACTION)
    assert [(i.item_type, i.text) for i in items] == [("post", "Zentora crunch is great"),
                                                      ("comment", "Agree, zentora rocks")]
    assert items[1].parent_external_id == items[0].external_id
    assert follow_links(PAGE, "http://127.0.0.1:9/t/zentora", EXTRACTION) == ["http://127.0.0.1:9/t/zentora?page=2"]


@pytest.mark.parametrize("bad", [{}, {"start_urls": ["ftp://x"], "item_selector": "a", "fields": {"text": "a"}},
                                 {"start_urls": ["http://a.test/"], "item_selector": "a", "fields": {}},
                                 {"start_urls": ["http://a.test/"], "item_selector": "a",
                                  "fields": {"text": "a", "cookie": "x"}}])
def test_invalid_extraction_configs(bad):
    with pytest.raises(ExtractionInvalid):
        validate_extraction(bad)


def test_live_collection_requires_recorded_approval():
    from core.config import Settings

    with pytest.raises(ValueError):
        Settings(CI_LIVE_COLLECTION="enabled", CI_LIVE_COLLECTION_APPROVED_AT=None)
    with pytest.raises(ValueError, match="CI_AUTHOR_HMAC_KEY"):
        Settings(CI_LIVE_COLLECTION="enabled", CI_LIVE_COLLECTION_APPROVED_AT="2026-12-01")
    Settings(CI_LIVE_COLLECTION="enabled", CI_LIVE_COLLECTION_APPROVED_AT="2026-12-01", CI_AUTHOR_HMAC_KEY="k" * 40)


# ------------------------------------------------------------------ IMAP gate
class _FakeImap:
    def __init__(self, host):
        self.host, self.calls = host, []

    def login(self, u, p):
        self.calls.append("login")

    def select(self, folder, readonly):
        assert readonly is True

    def search(self, charset, crit):
        return "OK", [b"1"]

    def fetch(self, num, what):
        assert "PEEK" in what                       # never marks messages as read
        return "OK", [(b"1", b"raw-email")]

    def logout(self):
        pass


def test_imap_poller_is_gated_even_with_an_injected_client():
    from consumer_intel.connectors.email_alerts import ImapMailbox
    from consumer_intel.fetcher import PolicyBlocked

    with pytest.raises(PolicyBlocked):
        list(ImapMailbox("imap.example.test", "u", "p", client_factory=_FakeImap).fetch_unseen())
    assert list(ImapMailbox("127.0.0.1", "u", "p", client_factory=_FakeImap).fetch_unseen()) == [b"raw-email"]


def test_ingestion_refused_outside_dev_without_a_unique_author_key(monkeypatch):
    from consumer_intel.pipeline import IngestionRefused, require_secure_author_key
    from core.config import settings

    monkeypatch.setattr(settings, "APP_ENV", "production")
    with pytest.raises(IngestionRefused):
        require_secure_author_key()
    monkeypatch.setattr(settings, "CI_AUTHOR_HMAC_KEY", "k" * 40)
    require_secure_author_key()


# ------------------------------------------------------------------ capability ceilings
_RANK = {"no": 0, "partial": 1, "yes": 2}


def test_declared_capabilities_never_exceed_what_the_code_implements():
    from consumer_intel.connectors import email_alerts, imports
    from consumer_intel.connectors.registry import CONNECTORS

    for sid, src in catalog.SOURCES.items():
        ceilings = []
        if sid in CONNECTORS:
            ceilings.append(CONNECTORS[sid].ceiling)
        if "email" in src.ingestion:
            ceilings.append(email_alerts.CAPABILITY_CEILING)
        if "import" in src.ingestion:
            ceilings.append(imports.CAPABILITY_CEILING)
        assert ceilings, f"{sid}: declared capabilities with no implementation"
        for cap, c in src.capabilities.items():
            best = max(_RANK[x[cap]] for x in ceilings)
            assert _RANK[c.support] <= best, f"{sid}.{cap} declares {c.support} beyond the implementation"


def test_known_partial_coverage_is_declared_partial_and_explained():
    s = catalog.SOURCES
    assert s["reddit_data_api"].capabilities["replies"].support == "partial"
    assert "more" in s["reddit_data_api"].capabilities["replies"].note
    assert s["hackernews_api"].capabilities["comments"].support == "partial"
    assert "not fetched" in s["hackernews_api"].capabilities["comments"].note.lower()
    for cap in ("comments", "replies"):
        assert s["mastodon_api"].capabilities[cap].support == "partial"
    assert "federat" in s["mastodon_api"].capabilities["comments"].note
    assert s["rss_feed"].capabilities["comments"].support == "no"


# ------------------------------------------------------------------ internal destinations (SSRF)
@pytest.mark.parametrize("ip", ["127.0.0.1", "127.8.9.10", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254",
                                "100.64.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255", "198.18.0.1",
                                "::1", "::", "fe80::1", "fc00::1", "fd12:3456::1", "ff02::1", "::ffff:127.0.0.1",
                                "::ffff:10.0.0.1", "::ffff:169.254.169.254", "64:ff9b::7f00:1", "64:ff9b::a00:1",
                                "2002:7f00:1::", "2001::1", "fe80::1%eth0", "not-an-ip"])
def test_internal_addresses_are_never_public(ip):
    from consumer_intel.fetcher import is_public_ip
    assert is_public_ip(ip) is False


@pytest.mark.parametrize("ip", ["93.184.216.34", "8.8.8.8", "2606:4700:4700::1111", "::ffff:8.8.8.8",
                                "64:ff9b::808:808"])
def test_public_addresses_are_public(ip):
    from consumer_intel.fetcher import is_public_ip
    assert is_public_ip(ip) is True


def _fake_dns(monkeypatch, answers):
    import socket as _s

    calls = []
    real = _s.getaddrinfo

    def fake(host, *a, **k):
        if host in answers:
            calls.append(host)
            seq = answers[host]
            ips = seq.pop(0) if isinstance(seq[0], list) else seq
            return [(_s.AF_INET6 if ":" in ip else _s.AF_INET, _s.SOCK_STREAM, 6, "", (ip, 0)) for ip in ips]
        return real(host, *a, **k)
    monkeypatch.setattr(_s, "getaddrinfo", fake)
    return calls


@pytest.mark.parametrize("env", ["staging", "production"])
def test_vet_destination_blocks_loopback_private_and_mixed_dns_outside_dev(monkeypatch, env):
    from consumer_intel.fetcher import PolicyBlocked, vet_destination
    from core.config import settings

    monkeypatch.setattr(settings, "APP_ENV", env)
    _fake_dns(monkeypatch, {"intranet.example.test": ["10.0.0.5"], "mixed.example.test": ["93.184.216.34", "127.0.0.1"],
                            "v6.example.test": ["fd00::7"], "ok.example.test": ["93.184.216.34"]})
    for host in ("127.0.0.1", "localhost", "::1", "[::1]", "169.254.169.254", "intranet.example.test",
                 "mixed.example.test", "v6.example.test"):
        with pytest.raises(PolicyBlocked) as e:
            vet_destination(host)
        assert e.value.code == "internal_destination", host
    assert vet_destination("ok.example.test") == "93.184.216.34"


def test_vet_destination_allows_loopback_only_in_dev_and_test(monkeypatch):
    from consumer_intel.fetcher import PolicyBlocked, vet_destination
    from core.config import settings

    for env in ("development", "test"):
        monkeypatch.setattr(settings, "APP_ENV", env)
        assert vet_destination("127.0.0.1") is None
    monkeypatch.setattr(settings, "APP_ENV", "test")
    _fake_dns(monkeypatch, {"intranet.example.test": ["10.0.0.5"]})
    with pytest.raises(PolicyBlocked):                       # private (non-loopback) is refused even in test
        vet_destination("intranet.example.test")


def test_scrapy_resolver_answers_only_pinned_addresses():
    from consumer_intel.web.spider import PinnedResolver

    class Rx:
        def __init__(self):
            self.addrs, self.done = [], False

        def resolutionBegan(self, r):
            pass

        def addressResolved(self, a):
            self.addrs.append(a.host)

        def resolutionComplete(self):
            self.done = True

    r = PinnedResolver(reactor=None, pins={"forum.example.test": "93.184.216.34"})
    a, b = Rx(), Rx()
    r.resolveHostName(a, "FORUM.example.test", 443)
    r.resolveHostName(b, "rebind.example.test", 443)
    assert a.addrs == ["93.184.216.34"] and b.addrs == [] and b.done


def test_renderer_pins_chromium_dns_to_vetted_addresses():
    from consumer_intel.web import render

    class F:
        pins = {"forum.example.test": "93.184.216.34"}
        scope = type("S", (), {"api_hosts": (), "allowlisted_hosts": ("forum.example.test",)})()

    seen = {}

    def factory(**kw):
        seen.update(kw)
        raise RuntimeError("stop before launching")
    with pytest.raises(RuntimeError):
        render.render_pages(F(), {"start_urls": ["https://forum.example.test/"]}, max_pages=1, browser_factory=factory)
    rules = [a for a in seen["args"] if a.startswith("--host-resolver-rules=")]
    assert rules == ["--host-resolver-rules=MAP forum.example.test 93.184.216.34, MAP * ~NOTFOUND"]
    assert "--no-proxy-server" in seen["args"]


# ------------------------------------------------------------------ secrets
@pytest.mark.parametrize("cfg", [
    {"access_token": "abc"}, {"Refresh-Token": "abc"}, {"API_KEY": "abc"}, {"apiKey": "abc"},
    {"Authorization": "x"}, {"client_secret": "x"}, {"x-api-key": "x"}, {"password": "x"}, {"key": "x"},
    {"nested": {"deep": [{"sessionId": "x"}]}}, {"header": "Bearer abcdefghijklmnop"},
    {"note": "authorization: Basic dXNlcjpwYXNzd29yZDEy"}, {"v": "AIzaSyA1234567890abcdefghijklmnopqrstuv"},
    {"v": "EAAGm0PX4ZCpsBAKZCZAsynthetic0000000000"}, {"v": "ya29.a0AfH6SMBsyntheticsyntheticsynthetic"},
    {"v": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.c3ludGhldGljc2lnbmF0dXJl"},
    {"feed_url": "https://feeds.example.test/rss?access_token=abc123"},
    {"api_base": "https://user:pass@api.example.test/v1"}, {"v": "ghp_aaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
    {"v": "AKIAABCDEFGHIJKLMNOP"}, {"v": "sk-syntheticsyntheticsynthetic1234"},
])
def test_secret_detection_by_name_and_pattern(cfg):
    from consumer_intel.secrets_guard import find_secrets
    assert find_secrets(cfg), cfg


def test_ordinary_config_is_not_flagged():
    from consumer_intel.secrets_guard import find_secrets
    cfg = {"api_base": "https://hn.algolia.com", "token_url": "https://www.reddit.com/api/v1/access_token",
           "queries": ["zentora", "keyword list"], "channel_id": "UC123", "max_pages": 5, "author_field": "user",
           "feed_url": "https://www.google.com/alerts/feeds/123/456", "keywords": ["Bearer of good news"]}
    assert find_secrets(cfg) == []


def test_redaction_of_urls_and_text():
    from consumer_intel.secrets_guard import redact_text, redact_url
    u = redact_url("https://u:p@api.example.test/x?id=3&access_token=SECRET&API_KEY=k2#f")
    assert u == "https://api.example.test/x?id=3#f"
    assert "SECRET" not in redact_text("failed GET with Bearer abcdefghijklmnopq and AIzaSyA1234567890abcdefghijklmnopqrstuv")
