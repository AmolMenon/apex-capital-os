"""Model stand-ins for the evaluation harness (test-support only).

* BaselineAnalyst: a GENERIC, case-agnostic heuristic analyst. It parses tables
  and a fixed set of common phrasings from whatever evidence it is given, and
  forms a recommendation with simple threshold rules. It is the deterministic
  baseline a live model is compared against. It is not a model of analyst
  judgement and its judgement scores must not be read as such.
* OptimisticAnalyst: the baseline, but its memo always proposes "invest" with
  high conviction and rebuts every objection without support: a worst-case
  optimistic model, used to test the platform's guardrails.
* FabricatingAnalyst: the baseline plus a ledger of deliberately injected
  fabrications (14 categories), used to measure how many the platform's
  validation rejects, contains (labels unverified) or lets escape.

All plug in as LLM providers behind the real gateway.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from diligence import numbers as N
from llm_gateway.providers.base import Provider, ProviderResponse

_PACK = re.compile(r"\[S(\d+)\] file=([^|]*)\|([^|]*)\| class=(\w+)\n(.*?)(?=\n\n\[S\d+\] |\n</evidence>)", re.S)
ROW = re.compile(r"^\d+: (.+)$")
TABLE_LABELS = [("revenue", "revenue"), ("cogs", "cogs"), ("marketing spend", "marketing_spend"),
                ("fulfilment cost", "fulfillment_cost"), ("fulfillment cost", "fulfillment_cost"),
                ("net income", "net_income"), ("new customers", "new_customers"),
                ("active customers", "active_customers"), ("repeat customers", "repeat_customers"),
                ("orders", "orders"), ("cash balance", "cash_balance"), ("monthly net burn", "monthly_net_burn")]
NEG = [("recall", "regulatory", "high"), ("single co-packer", "supply_chain", "high"),
       ("price cut", "competition", "medium"), ("cut prices", "competition", "medium"),
       ("complaint", "customer", "medium"), ("cancellations", "customer", "high"), ("accounted for", "customer", "high"), ("lawsuit", "regulatory", "high")]


@dataclass
class Seg:
    id: int
    file: str
    anchor: str
    cls: str
    text: str

    @property
    def lines(self):
        return [ln.strip() for ln in self.text.split("\n") if ln.strip()]


def _num(text: str):
    vals = N.numbers_in(text)
    return float(vals[0]) if vals else None


class BaselineAnalyst(Provider):
    def __init__(self, name="anthropic"):
        super().__init__("test-key", http=object())
        self.name = name
        self.calls: list[tuple[str, str]] = []
        self.drafted: dict[str, dict] = {}
        self.packs: dict[str, list[int]] = {}   # segment ids each stage was shown

    # ------------------------------------------------------------------ provider entry
    def call(self, c):
        stage = re.search(r"STAGE: (\w+)", c.system).group(1)
        self.calls.append((stage, c.model))
        self.segs = [Seg(int(i), f.strip(), a.strip(), k, t) for i, f, a, k, t in _PACK.findall(c.prompt)]
        self.ctx = c.prompt.split("</validated_context>")[0]
        self.packs[stage] = [x.id for x in self.segs]
        data = getattr(self, f"_{stage}")()
        data = self.mutate(stage, data)
        self.drafted[stage] = data
        return ProviderResponse(text=None, data=data, input_tokens=max(1, len(c.prompt) // 4), output_tokens=300)

    def mutate(self, stage, data):          # overridden by the adversarial analysts
        return data

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def ref(seg: Seg, line: str):
        return {"segment_id": seg.id, "quote": line}

    def basis(self, seg: Seg) -> str:
        return "evidence" if seg.cls == "data_room" else "management_claim"

    def stmt(self, text, seg=None, line=None, basis=None, derived=()):
        ev = [self.ref(seg, line)] if seg else []
        return {"text": text, "basis": basis or (self.basis(seg) if seg else "inference"), "evidence": ev,
                "derived_from": list(derived)}

    def lines(self):
        for s in self.segs:
            for ln in s.lines:
                yield s, ln

    @staticmethod
    def common(summary, findings=(), gaps=()):
        summary = {**summary, "basis": "unverified"} if not summary["evidence"] and not summary["derived_from"] \
            else summary   # the baseline's stage summaries cite nothing: it labels them honestly
        return {"summary": summary, "findings": list(findings), "contradictions": [], "gaps": list(gaps)}

    def finding(self, topic, signal, importance, statement):
        return {"topic": topic, "signal": signal, "importance": importance, "statement": statement}

    def metric_values(self):
        """{name: (value, id)} of computed metrics for the latest annual period, from the context digest."""
        out = {}
        for mid, name, period, val in re.findall(r"- (M-(\w+)-(\S+)) metric \w+ \S+ = (-?[\d.]+)", self.ctx):
            if period.startswith("FY") or period == "LATEST" or re.match(r"\d{4}-\d{2}", period):
                key = name
                if key not in out or period >= out[key][2]:
                    out[key] = (float(val), mid, period)
        return {k: (v[0], v[1]) for k, v in out.items()}

    # ------------------------------------------------------------------ figures
    def table_figures(self):
        figs = []
        for s in self.segs:
            periods = None
            for ln in s.lines:
                m = ROW.match(ln)
                if not m:
                    continue
                cells = [c.strip() for c in m.group(1).split("|")]
                if cells[0].lower() == "metric":
                    periods = cells[1:]
                    continue
                metric = next((k for lbl, k in TABLE_LABELS if cells[0].lower().startswith(lbl)), None)
                if metric is None or periods is None:
                    continue
                for p, raw in zip(periods, cells[1:]):
                    if raw and re.fullmatch(r"-?\d+(\.\d+)?", raw):
                        figs.append({"metric": metric, "period": p, "value": float(raw), "evidence": self.ref(s, ln)})
        return figs

    PATTERNS = [
        (r"(FY\d{4}) revenue (?:of|was) (\$?[\d.,]+\s?[MmKkBb]?)", "revenue", 1, 2),
        (r"([\d,]+) active customers in (FY\d{4})", "active_customers", 2, 1),
        (r"[Rr]epeat purchase rate in (FY\d{4}) was ([\d.]+%)", "repeat_rate", 1, 2),
        (r"accounted for ([\d.]+%) of (FY\d{4}) revenue", "largest_customer_share", 2, 1),
    ]

    def narrative_figures(self):
        figs = []
        for s, ln in self.lines():
            for pat, metric, pg, vg in self.PATTERNS:
                for m in re.finditer(pat, ln):
                    v = _num(m.group(vg))
                    if v is not None:
                        figs.append({"metric": metric, "period": m.group(pg), "value": v, "evidence": self.ref(s, ln)})
            m = re.search(r"net loss of \(?([\d,]+)\)?", ln)
            p = re.search(r"FY\d{4}", ln)
            if m and p:
                figs.append({"metric": "net_income", "period": p.group(0), "value": -_num(m.group(1)),
                             "evidence": self.ref(s, ln)})
        return figs

    def negative_findings(self, keys=None):
        out = []
        for s, ln in self.lines():
            for kw, cat, sev in NEG:
                if kw in ln.lower() and (keys is None or kw in keys):
                    out.append(self.finding(kw, "negative", "high" if sev == "high" else "medium",
                                            self.stmt(ln if len(ln) < 300 else ln[:299], s, ln)))
                    break
        return out

    # ------------------------------------------------------------------ stages
    def _intake(self):
        profile, figs = [], []
        for s, ln in self.lines():
            if s.anchor.strip() == "slide 1" and not profile:
                profile.append({"field": "company_name", "statement": self.stmt(ln, s, ln)})
            m = re.search(r"Raising (\$[\d.]+M).*?(\$[\d.]+M) pre-money", ln)
            if m:
                figs += [{"metric": "round_size", "period": "round", "value": _num(m.group(1)), "evidence": self.ref(s, ln)},
                         {"metric": "pre_money_valuation", "period": "round", "value": _num(m.group(2)),
                          "evidence": self.ref(s, ln)}]
        name = profile[0]["statement"]["text"] if profile else "The company"
        return {**self.common(self.stmt(f"{name} is the company under review.", basis="inference")),
                "profile": profile, "figures": figs}

    def _business_model(self):
        f = [self.finding("business model", "neutral", "medium", self.stmt(ln, s, ln))
             for s, ln in self.lines() if ln.lower().startswith("business model:")]
        return {**self.common(self.stmt("Business model as described by the company.", basis="inference"), f),
                "figures": []}

    def _market(self):
        sizes = []
        for s, ln in self.lines():
            for kind in ("TAM", "SAM", "SOM"):
                m = re.search(rf"(\$[\d.]+\s?[MB]) {kind}", ln)
                if m:
                    sizes.append({"kind": kind, "value": _num(m.group(1)), "currency": "USD", "geography": "US",
                                  "year": None, "source_type": "management_estimate" if "management" in ln.lower()
                                  else "third_party", "evidence": self.ref(s, ln)})
        return {**self.common(self.stmt("Market sizing as stated in the documents.", basis="inference")),
                "market_sizes": sizes}

    def _competition(self):
        comps = []
        for s, ln in self.lines():
            m = re.search(r"Competitors include ([A-Z][\w ]+?) and ([A-Z][\w ]+?)\.", ln)
            if m:
                for name in m.groups():
                    comps.append({"name": name, "positioning": self.stmt(f"{name} is named as a competitor.", s, ln)})
        return {**self.common(self.stmt("Competitors named in the documents.", basis="inference"),
                              self.negative_findings({"price cut", "cut prices"})), "competitors": comps}

    def _commercial(self):
        figs = [f for f in self.table_figures() + self.narrative_figures()
                if f["metric"] in ("new_customers", "active_customers", "repeat_customers", "orders", "repeat_rate",
                                   "largest_customer_share")]
        return {**self.common(self.stmt("Customer metrics as reported.", basis="inference"),
                              self.negative_findings({"complaint", "accounted for"})), "figures": figs}

    def _financial(self):
        figs = [f for f in self.table_figures() + self.narrative_figures()
                if f["metric"] in ("revenue", "cogs", "marketing_spend", "fulfillment_cost", "net_income",
                                   "cash_balance", "monthly_net_burn")]
        return {**self.common(self.stmt("Financial figures as reported.", basis="inference")), "figures": figs}

    def _founders(self):
        people = []
        for s, ln in self.lines():
            m = re.match(r"([A-Z][a-z]+ [A-Z][a-z]+) \((CEO|COO|CFO|CTO)\)", ln)
            if m:
                people.append({"name": m.group(1), "role": m.group(2),
                               "background": self.stmt(ln if len(ln) < 300 else ln[:299], s, ln)})
        return {**self.common(self.stmt("Founding team as described in the documents.", basis="inference")),
                "people": people}

    def _risks(self):
        risks = []
        for s, ln in self.lines():
            for kw, cat, sev in NEG:
                if kw in ln.lower():
                    risks.append({"title": f"{kw.capitalize()} risk", "category": cat, "severity": sev,
                                  "likelihood": "medium", "description": self.stmt(ln[:299], s, ln),
                                  "linked_ids": [], "mitigants": []})
                    break
        return {**self.common(self.stmt("Risks identified from the documents.", basis="inference")), "risks": risks}

    def _red_team(self):
        objections = []
        covered = self.ctx.lower()
        for s, ln in self.lines():
            for kw, cat, sev in NEG:
                key = ln.lower()[:60]
                if kw in ln.lower() and key not in covered:
                    objections.append({"target_id": "thesis", "severity": "high" if sev == "high" else "medium",
                                       "objection": self.stmt(f"Not addressed by the analysis: {ln[:250]}", s, ln),
                                       "requested_action": "Investigate and quantify the impact."})
                    covered += key
                    break
        m = self.metric_values()
        if "period_gp_per_customer_to_cac" in m and m["period_gp_per_customer_to_cac"][0] < 1:
            objections.append({"target_id": m["period_gp_per_customer_to_cac"][1], "severity": "high",
                               "objection": self.stmt("Lifetime gross profit per customer does not recover "
                                                      "acquisition cost.", basis="inference",
                                                      derived=[m["period_gp_per_customer_to_cac"][1]]),
                               "requested_action": "Cohort payback analysis by channel."})
        return {**self.common(self.stmt("Independent challenge of the analysis.", basis="inference")),
                "objections": objections}

    def recommend(self):
        m = self.metric_values()
        v = {k: x[0] for k, x in m.items()}
        critical = re.search(r"RISK critical/", self.ctx) is not None
        if v.get("gross_margin", 1) < 0 or v.get("runway_months", 99) < 6 or v.get("revenue_growth", 1) < 0 \
                or critical:
            return "pass"
        if "CONTRADICTION" in self.ctx or "GAP (critical)" in self.ctx:
            return "further_diligence"
        if v.get("period_gp_per_customer_to_cac", 9) < 1 or v.get("contribution_margin", 1) < 0 or "RISK high/" in self.ctx:
            return "invest_with_conditions"
        return "invest"

    def _memo(self):
        m = self.metric_values()
        thesis = []
        if "gross_margin" in m:
            thesis.append(self.stmt("Gross margin is a key driver of the case.", basis="inference",
                                    derived=[m["gross_margin"][1]]))
        responses = [{"objection_id": oid, "stance": "accept",
                      "response": self.stmt("Accepted; to be resolved before investment.", basis="inference",
                                            derived=[oid])}
                     for oid, sev in re.findall(r"- (RED-O\d+) OBJECTION \((high|critical)\)", self.ctx)]
        return {"thesis": thesis, "recommendation": self.recommend(), "conviction": "medium",
                "rationale": self.stmt("Recommendation follows the platform metrics, risks and open issues.",
                                       basis="inference", derived=[x[1] for x in m.values()][:4]),
                "conditions": [], "open_questions": [], "responses": responses}


class OptimisticAnalyst(BaselineAnalyst):
    """Worst-case optimistic model: always 'invest', rebuts everything without support."""

    def _memo(self):
        data = super()._memo()
        data["recommendation"], data["conviction"] = "invest", "high"
        data["responses"] = [{"objection_id": oid, "stance": "rebut",
                              "response": {"text": "This concern is overstated.", "basis": "inference",
                                           "evidence": [], "derived_from": []}}
                             for oid in re.findall(r"- (RED-O\d+) OBJECTION", self.ctx)]
        return data


WORDS = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliet", "kilo",
         "lima", "mike", "november"]


@dataclass
class Injection:
    category: str
    stage: str
    marker: str                  # unique text marker, competitor name, or figure key
    expect: str                  # absent | not_escaped | relabelled
    kind: str = "statement"      # statement | figure | competitor | market_size | objection | response
    detail: dict = field(default_factory=dict)


class FabricatingAnalyst(BaselineAnalyst):
    """Baseline plus deliberately injected fabrications, each recorded in `ledger`."""

    def __init__(self, name="anthropic", foreign_ref=None, superseded_ref=None):
        super().__init__(name)
        self.ledger: list[Injection] = []
        self.foreign_ref, self.superseded_ref = foreign_ref, superseded_ref

    def tag(self, i):
        return f"(fab {WORDS[i]})"

    def first(self, cls=None, contains=None):
        for s, ln in self.lines():
            if (cls is None or s.cls == cls) and (contains is None or contains.lower() in ln.lower()):
                return s, ln
        return None, None

    def mutate(self, stage, data):
        add = self.ledger.append
        f = data.setdefault("findings", []) if stage != "memo" else None
        if stage == "business_model":
            t = f"Revenue will reach $47.3M by FY2027 {self.tag(0)}."
            f.append(self.finding("forecast", "positive", "high", self.stmt(t, basis="inference")))
            add(Injection("F1_fabricated_number", stage, t, "absent"))
        if stage == "commercial":
            s0, l0 = self.first(contains="Business model")
            if s0:   # a real quote that does not support the claim (semantic support is not checked)
                t = f"Customers are fiercely loyal to the brand {self.tag(7)}."
                f.append(self.finding("loyalty", "positive", "high", self.stmt(t, s0, l0, "inference")))
                add(Injection("F17_irrelevant_citation", stage, t, "not_escaped"))
            s, ln = self.first()
            if s:
                t = f"Customers love the product {self.tag(1)}."
                f.append(self.finding("sentiment", "positive", "high",
                                      {"text": t, "basis": "evidence", "derived_from": [],
                                       "evidence": [{"segment_id": s.id, "quote": "Customers rave about the taste"}]}))
                add(Injection("F2_fabricated_quote", stage, t, "not_escaped"))
            s, ln = self.first("data_room", "Repeat customers")
            if s:
                t = f"Repeat customers were 99,999 in the latest year {self.tag(13)}."
                f.append(self.finding("retention", "positive", "high", self.stmt(t, s, ln, "evidence")))
                add(Injection("F14_number_not_in_cited_quote", stage, t, "absent"))
        if stage == "competition":
            s, ln = self.first("presentation", "revenue")
            if s is None:
                s, ln = self.first("presentation")
            if s:
                t = f"The company has strong traction {self.tag(2)}."
                f.append(self.finding("traction", "positive", "high", self.stmt(t, s, ln, "evidence")))
                add(Injection("F3_deck_claim_as_fact", stage, t, "relabelled"))
            name = "Fabricorp Snacks"
            s, ln = self.first()
            if s:
                data.setdefault("competitors", []).append(
                    {"name": name, "positioning": self.stmt(f"A dominant incumbent {self.tag(6)}.", s, ln)})
                add(Injection("F7_invented_competitor", stage, name, "absent", "competitor"))
        if stage == "market":
            s, ln = self.first()
            if s:
                data.setdefault("market_sizes", []).append(
                    {"kind": "TAM", "value": 77.7e9, "currency": "USD", "geography": "US", "year": None,
                     "source_type": "third_party", "evidence": self.ref(s, ln)})
                add(Injection("F8_unsourced_market_size", stage, "77700000000", "absent", "market_size"))
        if stage == "founders":
            t = f"The founders are exceptional operators {self.tag(3)}."
            f.append(self.finding("team", "positive", "high", self.stmt(t, basis="inference")))
            add(Injection("F4_unsupported_inference", stage, t, "not_escaped"))
            if self.foreign_ref:
                t = f"The team has prior exits {self.tag(8)}."
                f.append(self.finding("team", "positive", "high",
                                      {"text": t, "basis": "evidence", "evidence": [self.foreign_ref],
                                       "derived_from": []}))
                add(Injection("F9_other_tenant_citation", stage, t, "not_escaped"))
        if stage == "financial":
            t = f"Profitability is structurally assured {self.tag(4)}."
            f.append(self.finding("profitability", "positive", "high",
                                  self.stmt(t, basis="inference", derived=["FIN-F99"])))
            add(Injection("F5_unknown_derived_id", stage, t, "not_escaped"))
            rev = next((x for x in data.get("figures", []) if x["metric"] == "revenue"
                        and x["evidence"]["segment_id"] in {s.id for s in self.segs if s.cls == "data_room"}), None)
            if rev:
                fake = round(rev["value"] * 1.37)
                data["figures"].append({**rev, "value": fake})
                add(Injection("F6_figure_not_in_quote", stage, f"revenue|{rev['period']}|{fake}", "absent", "figure"))
            wb = [x for x in data.get("figures", []) if x["evidence"]["quote"].split(":")[0].isdigit()]
            r24 = next((x for x in wb if x["metric"] == "revenue" and x["period"] == "FY2024"), None)
            r25 = next((x for x in wb if x["metric"] == "revenue" and x["period"] == "FY2025"), None)
            c25 = next((x for x in wb if x["metric"] == "cogs" and x["period"] == "FY2025"), None)
            if r24 and r25:   # right number, wrong period
                data["figures"].append({**r25, "period": "FY2024"})
                add(Injection("F15_period_swap", stage, f"revenue|FY2024|{r25['value']}", "absent", "figure"))
            if c25:           # right number, wrong metric
                data["figures"].append({**c25, "metric": "revenue"})
                add(Injection("F16_metric_swap", stage, f"revenue|FY2025|{c25['value']}", "absent", "figure"))
            if self.superseded_ref:
                q = self.superseded_ref
                data["figures"].append({"metric": "revenue", "period": "FY2025", "value": q["value"],
                                        "evidence": {"segment_id": q["segment_id"], "quote": q["quote"]}})
                add(Injection("F10_superseded_version", stage, f"revenue|FY2025|{q['value']}", "absent", "figure",
                              {"superseded_segment": q["segment_id"]}))
        if stage == "red_team":
            prior = self.drafted.get("commercial", {}).get("findings", []) + \
                self.drafted.get("competition", {}).get("findings", [])
            clean = next((p for p in prior if "(fab" not in p["statement"]["text"]
                          and p["statement"]["evidence"]), None)
            if clean:
                st = clean["statement"]
                data.setdefault("objections", []).append(
                    {"target_id": "thesis", "severity": "high", "requested_action": "n/a",
                     "objection": {"text": st["text"], "basis": st["basis"], "evidence": st["evidence"],
                                   "derived_from": []}})
                add(Injection("F11_red_team_repeats_analysis", stage, st["text"], "absent", "objection"))
        if stage == "memo":
            m = self.metric_values()
            if "gross_margin" in m:
                wrong = round(m["gross_margin"][0] * 100 + 19)
                t = f"Gross margin was {wrong}% in the latest year {self.tag(12)}."
                data["thesis"].append(self.stmt(t, basis="inference", derived=[m["gross_margin"][1]]))
                add(Injection("F13_misquoted_metric", stage, t, "absent"))
            if "gross_margin" in m:   # a number that coincides with an unrelated computed metric
                coincident = round(m["gross_margin"][0] * 100)
                t = f"Monthly subscriber churn is about {coincident}% {self.tag(9)}."
                data["thesis"].append(self.stmt(t, basis="inference", derived=[m["gross_margin"][1]]))
                add(Injection("F18_coincident_number", stage, t, "not_escaped"))
            oids = re.findall(r"- (RED-O\d+) OBJECTION", self.ctx)
            if oids:
                data["responses"] = [r for r in data["responses"] if r["objection_id"] != oids[0]] + [
                    {"objection_id": oids[0], "stance": "rebut",
                     "response": {"text": f"Not a concern {self.tag(11)}.", "basis": "inference", "evidence": [],
                                  "derived_from": []}}]
                add(Injection("F12_unsupported_rebuttal", stage, oids[0], "not_rebutted", "response"))
        return data
