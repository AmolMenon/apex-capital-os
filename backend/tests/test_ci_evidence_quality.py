"""Consumer evidence quality: near-identical clusters, per-item quality, diligence questions (pure), and their
integration in company insights (Postgres). Synthetic, fictional items only."""
from consumer_intel import evidence_quality as EQ
from tests.test_ci_api import _company, _terms, team  # noqa: F401  (fixture + helpers)

COPY = "Loving Zentora crunch!! Best snack ever, use code GLOW10 for a discount today"
COPY2 = "Loving Zentora crunch so much!! Best snack ever, use code GLOW10 for a discount today"


def test_near_identical_clusters_catch_edited_copies_only():
    items = [(1, "a", COPY), (2, "b", COPY2), (3, "c", "Zentora crunch is overpriced for what you get honestly"),
             (4, "d", "short one"), (5, "e", "Different words entirely about a snack I did not enjoy at all")]
    assert EQ.near_identical_clusters(items) == [[1, 2]]


def test_item_quality_components():
    q = EQ.item_quality(text="x" * 100, platform="amazon", categories={"first_hand_experience": ["i have used"]},
                        products=["Zentora Crunch"], author_items=1, near_identical=False)
    assert q == {"score": 90, "band": "high", "components": {"first_hand": 30, "specific_length": 15,
                                                             "names_a_product": 15, "independent_author": 15,
                                                             "venue": 15}}
    low = EQ.item_quality(text=COPY, platform="instagram", categories={}, products=[], author_items=3,
                          near_identical=True)
    assert low["score"] == 0 and low["band"] == "low" and low["components"]["near_identical_wording"] == -30


def test_questions_report_counts_and_limits_not_conclusions():
    rows = [{"item_id": i, "platform": "forum", "author_key": f"a{i}", "cluster": None,
             "analysis": {"aspects": ["price"] if i < 3 else [], "signals": {}}, "categories": {},
             "quality": {"score": 40, "band": "medium"}, "example": {"item_id": i}} for i in range(10)]
    qs = {q["key"]: q for q in EQ.answer_questions(rows, total_items=10)}
    price = qs["price_barrier"]
    assert price["supporting_items"] == 3 and price["share_of_sample"] == 0.3 and price["support"] == "anecdotal"
    assert any("insufficient sample" in x for x in price["limits"]) and any("single source" in x for x in price["limits"])
    assert qs["repeat_purchase"]["supporting_items"] == 0 and qs["repeat_purchase"]["support"] == "no supporting items"
    assert qs["top_complaints"]["detail"]["by_aspect"] == {"price": 3}


def test_insights_include_quality_clusters_and_questions(client, team):  # noqa: F811
    H, (ws, _) = team
    a = _company(client, H["Analyst"], ws)
    _terms(client, H["Analyst"], a, brand=["Zentora"], product=["Zentora Crunch"])
    rows = [
        ("1", "amazon", "u1", "I have used Zentora crunch for two months and bought again, the jar is sturdy and the "
                              "taste is great"),
        ("2", "forum", "u2", "Zentora crunch is overpriced for what you get"),
        ("3", "instagram", "u3", COPY),
        ("4", "instagram", "u4", COPY2),
    ]
    csv_data = ("external_id,url,text,author,published_at,platform,item_type\n" + "".join(
        f'{i},https://example.test/{i},"{t}",{u},2026-03-01T00:00:00Z,{p},post\n' for i, p, u, t in rows)).encode()
    r = client.post(f"/api/v2/consumer-intel/companies/{a}/imports", headers=H["Analyst"],
                    files={"file": ("e.csv", csv_data, "text/csv")}, data={"format": "csv"})
    assert r.status_code == 201 and r.json()["collected"] == 4, r.text
    assert client.post(f"/api/v2/consumer-intel/companies/{a}/analyse", headers=H["Analyst"]).json()["analysed"] == 4
    ins = client.get(f"/api/v2/consumer-intel/companies/{a}/insights", headers=H["Viewer"]).json()
    assert ins["analyzer_version"] == "ci-rules-3"
    near = ins["near_identical"]
    assert near["items_in_clusters"] == 2 and near["independent_evidence_units"] == 3 and len(near["clusters"]) == 1
    eq = ins["evidence_quality"]
    assert eq["bands"]["high"] == 1 and "not a finding" in eq["disclaimer"]
    assert eq["categories"]["first_hand_experience"] == 1
    qs = {q["key"]: q for q in ins["questions"]}
    assert qs["repeat_purchase"]["supporting_items"] == 1 and qs["repeat_purchase"]["source_mix"] == {"amazon": 1}
    assert qs["price_barrier"]["supporting_items"] == 1 and qs["price_barrier"]["support"] == "anecdotal"
    assert qs["first_hand_use"]["examples"][0]["quality"] == 90
    assert qs["repeat_purchase"]["sample_size"] == 4
