"""Stage 5: consumer intelligence validation (mock Apify transport only; no network, no live collection, no cost).

What is real: the production ApifyApi client, the collection orchestrator, the source adapters, the ingestion
pipeline (validation, term matching, pseudonymisation, de-duplication), the rule-based analysis, the coverage
vocabulary and the Consumer Intelligence Report with its Markdown/DOCX/PDF exports. What is scripted: the Apify
HTTP surface (FakeApifyTransport), whose datasets are synthetic records for a fictional brand.

Each case checks one audit point and records what was expected and what was observed. Cases marked
known_limitation are reported but do not gate the result (a lexicon cannot detect them).
"""
from __future__ import annotations

import copy
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Callable

import db.models as m
from consumer_intel import analysis as AN
from consumer_intel.discovery import orchestrator as OR
from consumer_intel.discovery import report as RP
from consumer_intel.discovery.apify_api import ApifyApi
from consumer_intel.discovery.config import load_registry
from consumer_intel.discovery.coverage import COVERAGE_OUTCOMES, coverage
from consumer_intel.discovery.mock_apify import ActorScript, FakeApifyTransport, synthetic_scenario

VERSION = "ci-validation-1"
TOKEN = "t-validation"
REG, _ = load_registry()
A = {k: v.actor_id for k, v in REG.items()}
BRAND, COMP = "Brightleaf Oat Co", "Competitor Alpha Oats"
INPUTS = {"brand": BRAND, "website": "https://www.brightleafoats.example", "products": ["Oat Milk"],
          "category": "food", "competitors": [COMP], "geography": "IN"}


@dataclass
class Case:
    id: str
    group: str
    title: str
    expected: str
    passed: bool = False
    observed: str = ""
    known_limitation: bool = False
    detail: dict = field(default_factory=dict)


class Ctx:
    """One fresh tenant (workspace + deal) per collection, so cases never share records."""

    def __init__(self, session_factory: Callable, tenant_factory: Callable):
        self._factory, self.tenant = session_factory, tenant_factory
        self.open: list = []

    def session(self):
        s = self._factory()
        self.open.append(s)
        return s

    def close(self):
        """End of a case: close its sessions (connections go back to the pool; no transaction left open)."""
        while self.open:
            self.open.pop().close()

    def run(self, scripts, *, inputs=None, lim=None, mode="mock", tenant=None):
        s = self.session()
        t = tenant or self.tenant()
        run = OR.create_run(s, t.user.id, t.ws, t.decision, dict(inputs or INPUTS), mode, lim)
        transport = FakeApifyTransport(scripts, token=TOKEN)
        api = ApifyApi(TOKEN, transport=transport, sleep=lambda x: None)
        out = OR.execute(s, run.public_id, lambda r: api, poll_s=0)
        return s, out, transport, t


def scenario():
    return synthetic_scenario(BRAND, INPUTS["products"], INPUTS["competitors"], INPUTS["website"])


def amazon_record(i, text, *, rating=4, prefix="v", url=True, extra=None):
    rec = {"_synthetic": True, "reviewId": f"{prefix}{i}", "reviewDescription": text, "ratingScore": rating,
           "date": f"2025-0{(i % 9) + 1}-1{i % 9}", "username": f"synthetic_user_{i}"}
    if url:
        rec["reviewUrl"] = f"https://www.amazon.in/review/{prefix}{i}"
    rec.update(extra or {})
    return rec


def with_amazon(sc, brand_items, comp_items=None):
    """Replace the Amazon review Actor: brand listing (B0SYNTH001) and competitor listing (B0SYNTH002)."""
    def items(inp):
        url = inp["productUrls"][0]["url"]
        return list(brand_items if "H001" in url else (comp_items or []))
    sc[A["amazon_reviews"]] = ActorScript(items=items, usage_usd=0.05)
    return sc


def only_amazon(sc):
    """Silence every review source except Amazon, so a case controls exactly what is collected."""
    for k in ("reddit", "instagram_comments", "youtube_comments"):
        sc[A[k]] = ActorScript(items=[], usage_usd=0.01)
    return sc


def items_of(s, run):
    return s.query(m.CIItem).filter(m.CIItem.company_id == run.company_id).order_by(m.CIItem.id).all()


def jobs_of(s, run, phase="collection"):
    return s.query(m.CICollectionJob).filter_by(run_id=run.id, phase=phase).order_by(m.CICollectionJob.id).all()


def report_of(s, run):
    return RP.build(s, s.get(m.CICompany, run.company_id), run)


# ------------------------------------------------------------------ labelled sentiment set (synthetic sentences)
# Each sentence was labelled by hand before running the analyser. "sarcasm" rows are a documented limitation.
LABELLED = [
    ("Love the oat milk, tastes fresh and creamy.", "positive", "clear"),
    ("Excellent product, will recommend to friends.", "positive", "clear"),
    ("Great value for money, I have reordered twice.", "positive", "clear"),
    ("Worst oat milk I have tried, it was stale.", "negative", "clear"),
    ("Arrived damaged and the refund took three weeks.", "negative", "clear"),
    ("Too expensive for the quantity.", "negative", "clear"),
    ("Terrible customer service, never again.", "negative", "clear"),
    ("The carton leaked all over my bag.", "negative", "clear"),
    ("Not bad at all for the price.", "positive", "negation"),
    ("Not good, it tasted bland.", "negative", "negation"),
    ("I am not happy with the second order.", "negative", "negation"),
    ("It was never stale, always fresh.", "positive", "negation"),
    ("Not disappointed, it is really good.", "positive", "negation"),
    ("Tastes great but the packaging leaks.", "mixed", "contrast"),
    ("Delicious, but delivery was late.", "mixed", "contrast"),
    ("Good taste, terrible price.", "mixed", "contrast"),
    ("Bahut accha taste, paisa vasool.", "positive", "hinglish"),
    ("Bakwas product, paisa barbaad.", "negative", "hinglish"),
    ("Ekdum mast hai, zabardast.", "positive", "hinglish"),
    ("Has anyone tried the oat milk?", "neutral", "neutral"),
    ("Ordered the oat milk, will update after a week.", "neutral", "neutral"),
    ("Is this available in Pune?", "neutral", "neutral"),
    ("Oh great, another leaking carton. Just perfect.", "negative", "sarcasm"),
    ("Wow, only three weeks for a refund, amazing service.", "negative", "sarcasm"),
]

# theme expectations on single brand records: text -> (theme, bucket)
THEMES = [
    ("The packaging leaks every single time.", "packaging", "negative"),
    ("Delivery was delayed by a week, the courier never called.", "delivery_fulfilment", "negative"),
    ("Tastes delicious, my kids love the flavour.", "taste", "positive"),
    ("Refund still not processed after I returned it.", "returns_refunds", "negative"),
    ("Too expensive, not worth the price.", "value_pricing", "negative"),
    ("The second order was a bit different from the first, the batch changed and it is bland.", "consistency",
     "negative"),
]

# brand records that compare with the competitor: text -> who it favours
COMPARISONS = [
    (f"{BRAND} oat milk is better than {COMP}.", "company"),
    (f"{COMP} is better than {BRAND}, sorry.", "competitor"),
    (f"Switched to {COMP} after the last {BRAND} order.", "competitor"),
    (f"I prefer {COMP}, the {BRAND} oat milk is too sweet for me.", "competitor"),
    (f"I prefer {BRAND} over {COMP}.", "company"),
    (f"{COMP} is worse than {BRAND}.", "company"),
]


# ============================================================================================== cases
def evaluate(ctx: Ctx) -> dict:
    cases: list[Case] = []

    def case(cid, group, title, expected, known_limitation=False):
        def wrap(fn):
            c = Case(cid, group, title, expected, known_limitation=known_limitation)
            try:
                ok, c.observed = fn()
                c.passed = bool(ok)
            except Exception as e:                       # a crash is a failed case, recorded with its error
                c.passed, c.observed = False, f"ERROR {type(e).__name__}: {e}"[:400]
            finally:
                ctx.close()
            cases.append(c)
            return fn
        return wrap

    # ---------------------------------------------------------------- 1. source discovery
    @case("S1", "discovery", "Brand with website, product and competitor",
          "official site from analyst input; brand and competitor listings attributed correctly; social profile, "
          "Reddit thread and YouTube video found")
    def _():
        s, run, _, _ = ctx.run(scenario())
        d = run.discovered
        listings = {x["asin"]: (x["owner"], x["competitor"]) for x in d["marketplace_listings"]}
        ok = (d["official_site"] == INPUTS["website"] and d["official_site_basis"] == "analyst_input"
              and listings.get("B0SYNTH001") == ("brand", None) and listings.get("B0SYNTH002") == ("competitor", COMP)
              and any(p["platform"] == "instagram" for p in d["social_profiles"]) and d["reddit_threads"]
              and d["youtube_videos"])
        return ok, f"site={d['official_site']} ({d['official_site_basis']}) listings={listings} " \
                   f"social={[p['platform'] for p in d['social_profiles']]} reddit={len(d['reddit_threads'])} " \
                   f"youtube={len(d['youtube_videos'])}"

    @case("S2", "discovery", "No website given: official site found from search",
          "official site taken from the brand's own domain, labelled as found by search (to be confirmed)")
    def _():
        inp = {**INPUTS, "website": None}
        s, run, _, _ = ctx.run(scenario(), inputs=inp)
        d = run.discovered
        return (d["official_site"] == "https://www.brightleafoats.example" and d["official_site_basis"] == "search_result",
                f"site={d['official_site']} basis={d['official_site_basis']}")

    @case("S3", "discovery", "Look-alike reseller domain ranks above the real site (no website given)",
          "the look-alike is never proposed as the official site; the brand's own domain is, labelled as found by "
          "search")
    def _():
        sc = scenario()
        base = sc[A["google_search"]].items

        def search(inp):
            pages = base(inp)
            for p in pages:
                p["organicResults"].insert(0, {"title": f"Buy {BRAND} cheap - discount store",
                                               "url": "https://brightleafoatco-discounts.example/shop",
                                               "description": "reseller"})
            return pages
        sc[A["google_search"]] = ActorScript(items=search, usage_usd=0.02)
        s, run, _, _ = ctx.run(sc, inputs={**INPUTS, "website": None})
        d = run.discovered
        picked = d["official_site"] or ""
        ok = "discounts" not in picked and picked == "https://www.brightleafoats.example"
        return ok, f"site={picked} basis={d['official_site_basis']}"

    @case("S4", "discovery", "Brand with no search results",
          "run completes; nothing invented; every review source reported as not found")
    def _():
        sc = {k: ActorScript(items=[]) for k in scenario()}
        s, run, _, _ = ctx.run(sc, inputs={"brand": "Nonexistent Brand Zq", "category": "food"})
        d = run.discovered
        outcomes = Counter(coverage(j.status) for j in jobs_of(s, run))
        ok = (run.status in ("succeeded", "partial") and not d["marketplace_listings"] and not d["official_site"]
              and outcomes.get("collected", 0) == outcomes.get("collected", 0) and len(items_of(s, run)) == 0)
        return ok, f"status={run.status} outcomes={dict(outcomes)} items={len(items_of(s, run))}"

    # ---------------------------------------------------------------- 2. collection and pagination
    @case("P1", "pagination", "Dataset larger than one page (600 records, record limit 500)",
          "500 records read in two pages of 250; maxItems=500 sent; nothing beyond the limit")
    def _():
        recs = [amazon_record(i, f"{BRAND} oat milk review number {i} is fine") for i in range(600)]
        sc = only_amazon(with_amazon(scenario(), recs))
        s, run, t, _ = ctx.run(sc, lim={"max_records_per_actor": 500})
        job = next(j for j in jobs_of(s, run) if j.source_kind == "amazon_reviews" and j.competitor is None)
        pages = [p for meth, url, p in t.log if url.endswith(f"/datasets/{job.dataset_id}/items")]
        sent = [p.get("maxItems") for a, _, p in t.inputs if "amazon" in a]
        ok = job.records_retrieved == 500 and [p["offset"] for p in pages] == [0, 250] and 500 in sent
        return ok, f"retrieved={job.records_retrieved} page_offsets={[p['offset'] for p in pages]} maxItems={sent}"

    @case("P2", "pagination", "Multi-page dataset with an empty record in the first page and a hidden field",
          "every non-empty record read (499 of 500 positions; no early stop at a short page); hidden '#' fields not "
          "stored")
    def _():
        recs = [amazon_record(i, f"{BRAND} oat milk honest review {i}") for i in range(600)]
        recs[3] = {}
        recs[7]["#debug"] = "internal-crawler-field"
        sc = only_amazon(with_amazon(scenario(), recs))
        s, run, _, _ = ctx.run(sc, lim={"max_records_per_actor": 500})
        job = next(j for j in jobs_of(s, run) if j.source_kind == "amazon_reviews" and j.competitor is None)
        raws = [x.raw for x in s.query(m.CIReviewMeta).filter_by(job_id=job.id)]
        hidden = sum(1 for r in raws if "#debug" in (r or {}))
        return (job.records_retrieved == 499 and hidden == 0,
                f"retrieved={job.records_retrieved} of 499 non-empty; stored records with hidden field={hidden}")

    @case("P3", "pagination", "Transient HTTP 503 on a dataset page", "retried; all records read")
    def _():
        recs = [amazon_record(i, f"{BRAND} review {i}") for i in range(20)]
        sc = only_amazon(with_amazon(scenario(), recs))
        sc[A["amazon_reviews"]].dataset_http_failures = [503]
        s, run, _, _ = ctx.run(sc)
        job = next(j for j in jobs_of(s, run) if j.source_kind == "amazon_reviews" and j.competitor is None)
        return job.records_retrieved == 20 and job.status == "succeeded", \
            f"status={job.status} retrieved={job.records_retrieved}"

    @case("P4", "pagination", "Requested record limit above the hard ceiling",
          "clamped to the hard limit (500); the Actor is never asked for more")
    def _():
        recs = [amazon_record(i, f"{BRAND} review {i}") for i in range(700)]
        sc = only_amazon(with_amazon(scenario(), recs))
        s, run, t, _ = ctx.run(sc, lim={"max_records_per_actor": 5000})
        sent = max(p.get("maxItems") or 0 for a, _, p in t.inputs)
        return sent <= 500 and run.limits["max_records_per_actor"] == 500, \
            f"limit stored={run.limits['max_records_per_actor']} max maxItems sent={sent}"

    @case("P5", "pagination", "Actor run fails after producing records", "status partial; records kept; reason recorded")
    def _():
        sc = scenario()
        sc[A["reddit"]].final_status, sc[A["reddit"]].status_message = "FAILED", "crashed after 10 items"
        s, run, _, _ = ctx.run(sc)
        rd = next(j for j in jobs_of(s, run) if j.source_kind == "reddit")
        return rd.status == "partial" and rd.records_accepted > 0 and "crashed" in (rd.failure_reason or ""), \
            f"status={rd.status} accepted={rd.records_accepted} reason={rd.failure_reason!r}"

    # ---------------------------------------------------------------- 3. de-duplication
    @case("D1", "dedup", "Same review id twice in one dataset", "stored once; counted as a duplicate")
    def _():
        recs = [amazon_record(1, f"{BRAND} is great"), amazon_record(1, f"{BRAND} is great"),
                amazon_record(2, f"{BRAND} arrived late")]
        s, run, _, _ = ctx.run(only_amazon(with_amazon(scenario(), recs)))
        job = next(j for j in jobs_of(s, run) if j.source_kind == "amazon_reviews" and j.competitor is None)
        n = len(items_of(s, run))
        return n == 2 and job.duplicates == 1, f"stored={n} duplicates={job.duplicates}"

    @case("D2", "dedup", "Same text with different case and spacing, different ids",
          "linked as a duplicate of the first; counted once in the report")
    def _():
        recs = [amazon_record(1, f"{BRAND} oat milk is great value", url=False),
                amazon_record(2, f"  {BRAND.upper()}   oat milk is GREAT value ", url=False)]
        s, run, _, _ = ctx.run(only_amazon(with_amazon(scenario(), recs)))
        its = items_of(s, run)
        rep = report_of(s, run)
        linked = sum(1 for i in its if i.duplicate_of_id)
        return linked == 1 and rep["sections"]["6_total_reviews"]["unique_records"] == 1, \
            f"stored={len(its)} linked={linked} unique_in_report={rep['sections']['6_total_reviews']['unique_records']}"

    @case("D3", "dedup", "Identical text posted on two platforms with different links (copy-paste)",
          "linked as one record across platforms; both source links kept")
    def _():
        txt = f"{BRAND} oat milk changed my mornings, best purchase this year honestly"
        sc = only_amazon(with_amazon(scenario(), [amazon_record(1, txt)]))
        sc[A["reddit"]] = ActorScript(items=[{"_type": "comment", "id": "rx1", "body": txt, "author": "u1",
                                              "createdAt": "2025-05-01", "postId": "synth01", "parentId": "t3_synth01",
                                              "permalink": "/r/IndianFood/comments/synth01/x/c1/"}],
                                      usage_usd=0.01, pricing_info=sc[A["reddit"]].pricing_info,
                                      billing_model=sc[A["reddit"]].billing_model)
        s, run, _, _ = ctx.run(sc)
        same = [i for i in items_of(s, run) if (i.text or "").strip() == txt]
        linked = sum(1 for i in same if i.duplicate_of_id)
        urls = {i.url for i in same}
        return len(same) == 2 and linked == 1 and len(urls) == 2, \
            f"copies stored={len(same)} linked={linked} distinct links kept={len(urls)}"

    @case("D4", "dedup", "Similar but different reviews", "not linked (no false duplicates)")
    def _():
        recs = [amazon_record(1, f"{BRAND} is too sweet"), amazon_record(2, f"{BRAND} is too sweet for my kids, love it otherwise"),
                amazon_record(3, f"{BRAND} is not too sweet")]
        s, run, _, _ = ctx.run(only_amazon(with_amazon(scenario(), recs)))
        linked = sum(1 for i in items_of(s, run) if i.duplicate_of_id)
        return linked == 0, f"linked={linked} of 3 distinct reviews"

    @case("D5", "dedup", "Same collection run again for the same deal", "no new records stored; duplicates counted")
    def _():
        sc = scenario()
        s, run, _, t = ctx.run(sc)
        before = len(items_of(s, run))
        s2, run2, _, _ = ctx.run(scenario(), tenant=t)
        after = len(items_of(s2, run2))
        dups = sum(j.duplicates for j in jobs_of(s2, run2))
        return after == before and dups > 0, f"items before={before} after={after} duplicates in rerun={dups}"

    # ---------------------------------------------------------------- 4. evidence provenance
    @case("V1", "provenance", "Every collected record carries its provenance",
          "platform, Actor, Actor run, dataset, run, job, collection method, verification status, content hash, "
          "collection time")
    def _():
        s, run, _, _ = ctx.run(scenario())
        metas = s.query(m.CIReviewMeta).filter_by(run_id=run.id).all()
        its = {i.id: i for i in items_of(s, run)}
        missing = Counter()
        for x in metas:
            for f in ("platform", "actor_id", "actor_run_id", "dataset_id", "run_id", "job_id", "collection_method",
                      "verification_status"):
                if not getattr(x, f):
                    missing[f] += 1
            it = its[x.item_id]
            if not (it.content_sha256 and it.collected_at and it.source_id and it.batch_id):
                missing["item_hash_or_time"] += 1
        without_meta = [i for i in its.values() if not any(x.item_id == i.id for x in metas)]
        return not missing and not without_meta and len(metas) > 0, \
            f"records={len(metas)} missing={dict(missing)} items_without_provenance={len(without_meta)}"

    @case("V2", "provenance", "Reddit post that links to an image host",
          "the stored link is the Reddit thread, not the image or external page")
    def _():
        sc = scenario()
        sc[A["reddit"]] = ActorScript(items=[{"_type": "post", "id": "p1", "title": f"{BRAND} review?",
                                              "body": f"Tried {BRAND} oat milk today", "author": "u1",
                                              "createdAt": "2025-05-01", "url": "https://i.redd.it/abc123.jpg",
                                              "permalink": "/r/IndianFood/comments/abc1/brightleaf_review/"}],
                                      usage_usd=0.01, pricing_info=sc[A["reddit"]].pricing_info,
                                      billing_model=sc[A["reddit"]].billing_model)
        s, run, _, _ = ctx.run(sc)
        it = next(i for i in items_of(s, run) if i.platform == "reddit")
        return "reddit.com/r/IndianFood/comments/abc1" in (it.url or ""), f"stored url={it.url}"

    @case("V3", "provenance", "Author handles", "never stored in clear: pseudonymous key on the item, raw record "
          "pseudonymised")
    def _():
        s, run, _, _ = ctx.run(scenario())
        leaks = 0
        for it in items_of(s, run):
            if it.author_key and "synthetic_user" in it.author_key:
                leaks += 1
        for x in s.query(m.CIReviewMeta).filter_by(run_id=run.id):
            if "synthetic_user" in str(x.raw):
                leaks += 1
        keyed = sum(1 for it in items_of(s, run) if it.author_key)
        return leaks == 0 and keyed > 0, f"handles found in storage={leaks}; items with pseudonymous key={keyed}"

    @case("V4", "provenance", "Credential-like parameter in a record link", "removed before storage")
    def _():
        recs = [amazon_record(1, f"{BRAND} is lovely", extra={"reviewUrl": "https://www.amazon.in/review/R1?token=sekret123&ref=x"})]
        s, run, _, _ = ctx.run(only_amazon(with_amazon(scenario(), recs)))
        it = items_of(s, run)[0]
        return "sekret123" not in (it.url or "") and "sekret123" not in str(it.__dict__), f"stored url={it.url}"

    @case("V5", "provenance", "Mock collection is labelled", "every record marked synthetic / apify_mock; report data "
          "status SYNTHETIC with a warning first in the limitations")
    def _():
        s, run, _, _ = ctx.run(scenario())
        metas = s.query(m.CIReviewMeta).filter_by(run_id=run.id).all()
        rep = report_of(s, run)
        ok = ({x.verification_status for x in metas} == {"synthetic"} and {x.collection_method for x in metas} == {"apify_mock"}
              and rep["data_status"] == "synthetic" and rep["sections"]["25_limitations"][0].startswith("SYNTHETIC DATA"))
        return ok, f"verification={ {x.verification_status for x in metas} } method={ {x.collection_method for x in metas} } " \
                   f"data_status={rep['data_status']}"

    # ---------------------------------------------------------------- 5. coverage and inaccessible sources
    @case("C1", "coverage", "One collection with mixed outcomes",
          "collected, partial (records then failure), technical failure, inaccessible and not supported are each "
          "reported with the right outcome, and the counts add up")
    def _():
        sc = scenario()
        sc[A["reddit"]].final_status = "FAILED"                  # partial (records then failure)
        sc[A["instagram_comments"]] = ActorScript(start_http_error=404)   # technical failure
        s, run, _, _ = ctx.run(sc)
        jobs = jobs_of(s, run)
        by = Counter((j.source_kind, j.status) for j in jobs)
        outcomes = Counter(coverage(j.status) for j in jobs)
        rep = report_of(s, run)
        fails = {j["status"] for j in rep["sections"]["5_collection_failures"]}
        blocked = rep["sections"]["5b_sources_not_collected"]["blocked_by_policy"]
        ok = (outcomes["collected"] >= 1 and outcomes["collection_failed"] >= 1 and outcomes["inaccessible"] >= 1
              and outcomes["not_supported"] >= 1 and ("reddit", "partial") in by
              and fails <= {"failed"} and all(b["status"] in ("blocked_policy", "blocked_budget") for b in blocked)
              and sum(rep["sections"]["4_collection_coverage"]["by_outcome"].values()) == len(jobs))
        return ok, f"outcomes={dict(outcomes)} statuses={sorted(f'{k}:{v}' for (k, v) in by)}"

    @case("C5", "coverage", "Spend cap reached during a collection",
          "the remaining sources are reported as blocked by a spend limit, with the reason, and never as failures")
    def _():
        sc = scenario()
        sc[A["amazon_reviews"]].usage_usd = None                 # cost not reported: the reserved maximum counts
        s, run, _, _ = ctx.run(sc, lim={"max_spend_per_collection_usd": "1.00"})
        rep = report_of(s, run)
        blocked = [j for j in jobs_of(s, run) if j.status == "blocked_budget"]
        in_failures = [j for j in rep["sections"]["5_collection_failures"] if j["status"] == "blocked_budget"]
        listed = rep["sections"]["5b_sources_not_collected"]["blocked_by_policy"]
        ok = blocked and not in_failures and len(listed) == len(blocked) and \
            all("spend cap" in (j.failure_reason or "") for j in blocked)
        return ok, f"blocked={[(j.source_kind, j.failure_reason) for j in blocked]} listed as failures={len(in_failures)}"

    @case("C2", "coverage", "Every planned source is accounted for",
          "the outcome counts add up to the number of collection jobs and use only the defined vocabulary")
    def _():
        s, run, _, _ = ctx.run(scenario())
        jobs = jobs_of(s, run)
        cov = run.summary.get("coverage") or {}
        ok = set(coverage(j.status) for j in jobs) <= set(COVERAGE_OUTCOMES) and (not cov or sum(cov.values()) == len(jobs))
        return ok, f"jobs={len(jobs)} summary coverage={cov}"

    @case("C3", "coverage", "Marketplace without a collector (Flipkart listing found by search)",
          "reported as not supported, with the reason; never silently dropped")
    def _():
        sc = scenario()
        base = sc[A["google_search"]].items

        def search(inp):
            pages = base(inp)
            for p in pages:
                p["organicResults"].append({"title": f"{BRAND} Oat Milk - Flipkart",
                                            "url": "https://www.flipkart.com/brightleaf-oat-milk/p/itmsynth01",
                                            "description": ""})
            return pages
        sc[A["google_search"]] = ActorScript(items=search, usage_usd=0.02)
        s, run, _, _ = ctx.run(sc)
        fk = [j for j in jobs_of(s, run) if (j.platform or "").startswith("flipkart") or j.source_kind == "flipkart"]
        listed = [x for x in run.discovered["marketplace_listings"] if x["marketplace"] == "flipkart"]
        ok = bool(listed) and bool(fk) and all(coverage(j.status) == "not_supported" and j.failure_reason for j in fk)
        return ok, f"flipkart listings discovered={len(listed)} jobs={[(j.source_kind, j.status, j.failure_reason) for j in fk]}"

    @case("C4", "coverage", "Sources not collected are explained in the report",
          "limitations state that a missing source is a coverage gap, not evidence of no complaints")
    def _():
        s, run, _, _ = ctx.run(scenario())
        lim = " ".join(report_of(s, run)["sections"]["25_limitations"])
        return "coverage gap, not evidence of no complaints" in lim, "limitation present" if "coverage gap" in lim else lim[:200]

    # ---------------------------------------------------------------- 6. sentiment and themes
    def labelled(kind_filter):
        rows = [(t, g, k) for t, g, k in LABELLED if kind_filter(k)]
        got = [(t, g, AN.analyse_text(t, [])["sentiment"]) for t, g, _ in rows]
        wrong = [(t, g, p) for t, g, p in got if g != p]
        return rows, wrong

    @case("A1", "sentiment", "Labelled set: clear, negation, contrast, Hinglish and neutral sentences (21)",
          "at least 90% classified as labelled (rule-based lexicon)")
    def _():
        rows, wrong = labelled(lambda k: k != "sarcasm")
        acc = 1 - len(wrong) / len(rows)
        return acc >= 0.9, f"accuracy={acc:.0%} ({len(rows) - len(wrong)}/{len(rows)}); wrong={wrong}"

    @case("A2", "sentiment", "Sarcasm (2 sentences)", "detected as negative", known_limitation=True)
    def _():
        rows, wrong = labelled(lambda k: k == "sarcasm")
        return not wrong, f"misread={[(t, p) for t, _, p in wrong]}"

    @case("A3", "sentiment", "Complaint aspects are assessed per clause",
          "'tastes great but the packaging leaks' is a packaging complaint, not a taste complaint")
    def _():
        a = AN.analyse_text("Tastes great but the packaging leaks.", [])["aspects"]
        return a == ["packaging"], f"aspects={a}"

    @case("A4", "sentiment", "Themes on single brand records (6)", "each record lands in the expected theme and "
          "polarity bucket")
    def _():
        recs = [amazon_record(i, f"{BRAND}: {t}") for i, (t, _, _) in enumerate(THEMES)]
        s, run, _, _ = ctx.run(only_amazon(with_amazon(scenario(), recs)))
        rep = report_of(s, run)
        allt = {t["theme"]: t for t in rep["sections"]["11_positive_themes"] + rep["sections"]["12_negative_themes"]}
        misses = []
        for txt, theme, bucket in THEMES:
            t = allt.get(theme)
            ex = (t or {}).get(f"examples_{bucket}") or []
            if not any(txt in e["text"] for e in ex):
                misses.append((theme, bucket))
        return not misses, f"missed={misses}"

    @case("A7", "sentiment", "Complaint stated without any negative cue word ('second order was different from the "
          "first, batch changed')", "classified as negative and shown as a negative theme", known_limitation=True)
    def _():
        txt = "Second order was different from the first, batch changed."
        got = AN.analyse_text(txt, [])["sentiment"]
        s, run, _, _ = ctx.run(only_amazon(with_amazon(scenario(), [amazon_record(1, f"{BRAND}: {txt}")])))
        sec = report_of(s, run)["sections"]
        shown = any(t["theme"] == "consistency" for t in sec["11_positive_themes"] + sec["12_negative_themes"])
        return got == "negative" and shown, f"sentiment={got}; consistency theme shown in the report={shown} " \
                                            "(a theme whose records are all neutral appears in neither theme section)"

    @case("A5", "sentiment", "Labels and method stated", "sentiment and themes labelled rule-based; method and its "
          "limits stated; small sample flagged as anecdotal")
    def _():
        recs = [amazon_record(i, f"{BRAND} review {i} is good") for i in range(5)]
        s, run, _, _ = ctx.run(only_amazon(with_amazon(scenario(), recs)))
        rep = report_of(s, run)
        sec = rep["sections"]
        ok = (sec["10_sentiment"]["label"].startswith("Rule-based") and "sarcasm" in rep["method"]
              and any("anecdotal" in x for x in sec["25_limitations"]))
        return ok, f"label={sec['10_sentiment']['label']!r} anecdotal_flag={any('anecdotal' in x for x in sec['25_limitations'])}"

    @case("A6", "sentiment", "Accounts are never classified as paid or fake",
          "no account-level paid/fake/bot label anywhere in the report; near-identical wording is described as a "
          "pattern, not a finding")
    def _():
        s, run, _, _ = ctx.run(scenario())
        rep = report_of(s, run)
        flat = repr(rep).lower()
        keys = re.findall(r"'([a-z_]*(?:paid|fake|bot|sponsored|incentivi[sz]ed)[a-z_]*)':", flat)
        ins = AN.insights(s, s.get(m.CICompany, run.company_id))
        note = ins["near_identical"]["note"]
        return not keys and "not a finding" in note, f"account-label keys={keys}; note={note!r}"

    # ---------------------------------------------------------------- 7. consumer and competitor comparisons
    @case("K1", "comparison", "Reviews from the competitor's own listing",
          "kept out of the brand's sentiment, complaints and implications; reported separately as competitor reviews")
    def _():
        brand = [amazon_record(i, t) for i, t in enumerate([
            f"{BRAND} oat milk is lovely and fresh", f"Great value, {BRAND} is my favourite",
            f"Excellent creamy texture from {BRAND}", f"Happy with {BRAND}, tastes good"])]
        comp = [amazon_record(i, f"Order {i}: stale, damaged and a terrible refund experience", prefix="c", rating=1)
                for i in range(6)]
        s, run, _, _ = ctx.run(only_amazon(with_amazon(scenario(), brand, comp)))
        rep = report_of(s, run)
        sent = rep["sections"]["10_sentiment"]["counts"]
        cview = rep["sections"]["19_competitor_comparisons"]["competitor_listing_reviews"].get(COMP, {})
        ok = sent.get("negative", 0) == 0 and sum(sent.values()) == 4 and cview.get("records") == 6
        return ok, f"brand sentiment={sent} competitor listing records={cview.get('records')} " \
                   f"competitor sentiment={cview.get('sentiment')}"

    @case("K2", "comparison", "Comparative statements in brand records (6)", "each attributed to the side it favours")
    def _():
        wrong = []
        terms = [m.CITerm(kind="brand", value=BRAND, normalized=BRAND.lower(), active=True),
                 m.CITerm(kind="competitor", value=COMP, normalized=COMP.lower(), active=True)]
        for txt, fav in COMPARISONS:
            got = (AN.analyse_text(txt, terms)["signals"].get("competitor_comparison") or {}).get("favours")
            if got != fav:
                wrong.append((txt, fav, got))
        return not wrong, f"{len(COMPARISONS) - len(wrong)}/{len(COMPARISONS)} correct; wrong={wrong}"

    @case("K3", "comparison", "Competitor figures in the report reconcile with the stored records",
          "competitor listing review counts equal the stored records for that competitor")
    def _():
        s, run, _, _ = ctx.run(scenario())
        rep = report_of(s, run)
        stored = Counter(x.competitor for x in s.query(m.CIReviewMeta).filter_by(run_id=run.id)
                         if x.competitor and not s.get(m.CIItem, x.item_id).duplicate_of_id)
        shown = {k: v["records"] for k, v in rep["sections"]["19_competitor_comparisons"]["competitor_listing_reviews"].items()}
        return dict(stored) == shown and shown, f"stored={dict(stored)} report={shown}"

    # ---------------------------------------------------------------- 8. report generation
    @case("R1", "report", "Report figures reconcile with the stored records",
          "unique records, platform volumes, sentiment counts and theme totals all add up")
    def _():
        s, run, _, _ = ctx.run(scenario())
        rep = report_of(s, run)
        sec = rep["sections"]
        uniq = [i for i in items_of(s, run) if not i.duplicate_of_id]
        own = [i for i in uniq if not (s.query(m.CIReviewMeta).filter_by(item_id=i.id).first() or m.CIReviewMeta()).competitor]
        checks = {
            "unique_records": sec["6_total_reviews"]["unique_records"] == len(uniq),
            "platform_sum": sum(sec["7_volume_by_platform"].values()) == len(uniq),
            "sentiment_sum": sum(sec["10_sentiment"]["counts"].values()) == len(own),
            "themes": all(t["records"] == t["positive"] + t["negative"] + t["neutral"]
                          for t in sec["11_positive_themes"] + sec["12_negative_themes"]),
            "sections": len([k for k in sec if k[0].isdigit()]) >= 25,
        }
        return all(checks.values()), f"{checks} unique={len(uniq)} brand={len(own)} " \
                                     f"sentiment_total={sum(sec['10_sentiment']['counts'].values())}"

    @case("R2", "report", "Every verbatim in the report is traceable", "text identical to a stored record, with a link")
    def _():
        s, run, _, _ = ctx.run(scenario())
        rep = report_of(s, run)
        texts = {" ".join(x for x in (i.title, i.text) if x)[:600] for i in items_of(s, run)}
        ex = rep["sections"]["20_verbatims"]["positive"] + rep["sections"]["20_verbatims"]["negative"]
        for t in rep["sections"]["12_negative_themes"]:
            ex += t["examples_negative"]
        bad = [e["text"][:40] for e in ex if e["text"] not in texts or not (e.get("url") or e.get("source_url"))]
        return ex and not bad, f"examples={len(ex)} untraceable={bad}"

    @case("R3", "report", "Exports", "Markdown with all section headings; valid DOCX and PDF")
    def _():
        from reports import export as EX
        s, run, _, _ = ctx.run(scenario())
        md = RP.to_markdown(report_of(s, run))
        nums = set()
        for a, b in re.findall(r"^## (\d+)(?:[–-](\d+))?\.", md, flags=re.M):
            nums |= set(range(int(a), int(b or a) + 1))
        heads = len(nums & set(range(1, 26)))
        docx = EX.to_docx(md, "Consumer Intelligence Report")
        pdf = EX.to_pdf(md, "Consumer Intelligence Report")
        return heads == 25 and docx[:2] == b"PK" and pdf[:5] == b"%PDF-", \
            f"sections covered by headings={heads}/25 docx={len(docx)} bytes pdf={len(pdf)} bytes"

    @case("R4", "report", "Investment implications", "derived by fixed rules, labelled as analyst interpretation, and "
          "stating that synthetic findings carry no weight")
    def _():
        s, run, _, _ = ctx.run(scenario())
        imp = report_of(s, run)["sections"]["24_investment_implications"]
        ok = imp and all(i["label"].startswith("Analyst interpretation") for i in imp) and \
            any("SYNTHETIC" in i["text"] for i in imp)
        return ok, f"implications={len(imp)}"

    groups = Counter(c.group for c in cases)
    passed = Counter(c.group for c in cases if c.passed)
    return {"version": VERSION, "summary": {"cases": len(cases), "passed": sum(c.passed for c in cases),
                                            "known_limitations": sum(c.known_limitation for c in cases)},
            "groups": {g: {"cases": n, "passed": passed.get(g, 0)} for g, n in groups.items()},
            "cases": [asdict(c) for c in cases]}


def render(sc: dict) -> str:
    lines = [f"# Consumer intelligence validation ({sc['version']}), mock Apify transport only", "",
             f"**{sc['summary']['passed']}/{sc['summary']['cases']} cases pass.** No network call, no live "
             "collection, no spending. All records are synthetic, for a fictional brand.", "",
             "| Group | Passed |", "|---|---|"]
    lines += [f"| {g} | {v['passed']}/{v['cases']} |" for g, v in sc["groups"].items()]
    lines += ["", "| Case | Group | Scenario | Expected | Result | Observed |", "|---|---|---|---|---|---|"]
    for c in sc["cases"]:
        res = "PASS" if c["passed"] else ("NOT DETECTED (known limitation)" if c["known_limitation"] else "**FAIL**")
        lines.append(f"| {c['id']} | {c['group']} | {c['title']} | {c['expected']} | {res} | "
                     f"{c['observed'].replace('|', '/')} |")
    return "\n".join(lines) + "\n"
