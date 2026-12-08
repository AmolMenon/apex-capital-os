"""Deterministic validation of model drafts (the trust boundary).

Nothing a model returns is stored as-is:
* Evidence references must name a segment of THIS decision (tenant-scoped tool),
  whose stored text still matches its hash, and contain the quote verbatim
  (after the platform's canonical normalisation). Otherwise the reference is dropped.
* Basis labels are enforced:
  - evidence         needs >= 1 verified quote from a data-room record; with only
                     presentation (pitch deck) quotes it becomes management_claim;
                     with none it becomes unverified.
  - management_claim needs >= 1 verified quote; otherwise unverified.
  - inference        needs verified quotes or known ids in derived_from; otherwise unverified.
* Numbers: every number in a statement must appear in its verified quotes, in the
  items it is derived from, or among validated figures / computed metrics. A
  statement with an unsupported number is REJECTED (never stored), whatever its label.
* Structured items (figures, market sizes, competitors, people) are dropped unless
  their value or name appears in a verified quote.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Callable, Optional

from diligence import numbers as N
from diligence import relevance as R
from diligence import support as SUP
from diligence.playbook import Playbook
from diligence.schemas import DraftRef, DraftStatement, QuoteRef, Source, Statement, ValidationReport
from services.ingestion_service import IngestionService

MIN_QUOTE_CHARS = 8
_norm = IngestionService.normalize_text


class Validator:
    def __init__(self, get_segment: Callable[[int], Optional[dict]], playbook: Playbook, *,
                 known_ids: set[str], numbers_by_id: dict[str, set[Decimal]], global_numbers: set[Decimal],
                 report: ValidationReport, subjects: tuple[str, ...] = (), others: tuple[str, ...] = ()):
        self._get_segment = get_segment
        self._playbook = playbook
        self._segments: dict[int, Optional[dict]] = {}
        self.known_ids = known_ids
        self.numbers_by_id = numbers_by_id
        self.global_numbers = global_numbers
        self.report = report
        self.sources: dict[str, Source] = {}
        self.subjects = tuple(s for s in subjects if s)     # the company's name(s), for the semantic check
        self.others = tuple(o for o in others if o)         # competitors: their figures are not the company's

    # ------------------------------------------------------------------ references
    def segment(self, segment_id: int) -> Optional[dict]:
        if segment_id not in self._segments:
            self._segments[segment_id] = self._get_segment(segment_id)
        return self._segments[segment_id]

    def source_class(self, seg: dict) -> str:
        from diligence.playbook import classify_source

        return classify_source(self._playbook, seg["filename"], seg.get("provenance"))

    def ref(self, r: DraftRef) -> Optional[QuoteRef]:
        self.report.refs_checked += 1
        seg = self.segment(int(r.segment_id))
        quote = (r.quote or "").strip()
        reason = None
        if seg is None:
            reason = "ref_unknown_segment"
        elif not seg.get("integrity_verified", False):
            reason = "ref_integrity_failed"
        elif not seg.get("latest_version", True):
            reason = "ref_superseded_version"   # outdated: the document was replaced by a newer version
        elif len(_norm(quote)) < MIN_QUOTE_CHARS:
            reason = "ref_quote_too_short"
        elif _norm(quote) not in _norm(seg["text"]):
            reason = "ref_quote_not_in_source"
        if reason:
            self.report.refs_rejected += 1
            self.report.note(reason)
            return None
        sid = str(seg["segment_id"])
        if sid not in self.sources:
            self.sources[sid] = Source(segment_id=seg["segment_id"], document_id=seg["document_id"],
                                       version_id=seg["version_id"], version_no=seg["version_no"],
                                       filename=seg["filename"], anchor_label=seg["anchor_label"],
                                       text_sha256=seg["text_sha256"], source_class=self.source_class(seg))
        return QuoteRef(segment_id=seg["segment_id"], quote=quote)

    def ref_class(self, q: QuoteRef) -> str:
        return self.sources[str(q.segment_id)].source_class

    # ------------------------------------------------------------------ statements
    def statement(self, d: DraftStatement, extra_numbers: set[Decimal] = frozenset()) -> Optional[Statement]:
        refs = [q for q in (self.ref(r) for r in d.evidence) if q is not None]
        derived = [i for i in d.derived_from if i in self.known_ids]
        if len(derived) != len(d.derived_from):
            self.report.note("derived_from_unknown_id")
        basis, issues = d.basis, []
        if refs:   # relevance screen (lexical, NOT entailment): a quote sharing nothing with the claim
            relevant = [q for q in refs if R.relevant(d.text, q.quote)]
            if len(relevant) < len(refs):
                self.report.note("citation_not_relevant")
                if not relevant:
                    issues.append("citation_not_relevant")
            refs = relevant
        if refs:   # semantic check (M7): does each quote support the claim, or contradict or mislead?
            refs, sem_issues = self._semantic(d.text, refs)
            issues += [i for i in sem_issues if i not in issues]
        if basis == "evidence":
            if not refs:
                basis, issues = "unverified", issues + ["evidence_not_verified"]
            elif all(self.ref_class(q) == "presentation" for q in refs):
                basis, issues = "management_claim", issues + ["presentation_only"]
            elif all(self.ref_class(q) == "public_consumer" for q in refs):
                issues = issues + ["public_consumer_source"]   # what consumers said, not a company fact
        elif basis == "management_claim" and not refs:
            basis, issues = "unverified", issues + ["evidence_not_verified"]
        elif basis == "inference" and not refs and not derived:
            basis, issues = "unverified", issues + ["inference_without_basis"]
        elif basis == "inference" and refs and not derived and \
                all(self.ref_class(q) == "presentation" for q in refs):
            issues = issues + ["presentation_only"]   # an inference resting only on the company's own pitch
        # Numbers must come from this statement's own verified quotes, or from the items
        # it cites in derived_from; a number borrowed from a cited metric/figure is only
        # accepted if the statement names that item's concept (no "62% churn" taken
        # from a 62% gross margin). The run's other numbers are NOT a free pool.
        allowed = set(extra_numbers)
        for q in refs:
            allowed.update(N.numbers_in(q.quote))
        text_l = d.text.lower()
        concept_mismatch = False
        for i in derived:
            nums = self.numbers_by_id.get(i, set())
            if _concept_ids(i) and not any(k in text_l for k in _concept_ids(i)):
                if any(N.supported(v, nums, b) and not N.supported(v, allowed, b) for v, b in N._scan(d.text)):
                    concept_mismatch = True
                continue
            allowed.update(nums)
        bad = N.unsupported_numbers(d.text, allowed)
        if bad or concept_mismatch:
            self.report.statements_rejected += 1
            self.report.note("number_concept_mismatch" if concept_mismatch and not bad else "unsupported_numbers")
            return None
        if issues:
            self.report.statements_downgraded += 1
            for i in issues:
                self.report.note(i)
        return Statement(text=d.text.strip(), basis=basis, evidence=refs, derived_from=derived, issues=issues)

    def _semantic(self, text: str, refs: list[QuoteRef]) -> tuple[list[QuoteRef], list[str]]:
        kept, issues, removed = [], [], []
        for q in refs:
            a = SUP.assess(text, q.quote, subjects=self.subjects, others=self.others)
            if a.keeps_citation:
                kept.append(q)
                for r in a.reasons:                       # qualified: forward-looking or scope overreach
                    if r not in issues:
                        issues.append(r)              # noted once, with the statement's other issues
            else:
                self.report.note(f"citation_{a.verdict}")
                for r in a.reasons:
                    self.report.note(r)
                removed.append(a.verdict)
        if "contradicts" in removed:
            issues.append("contradicted_by_citation")     # the claim's own evidence says the opposite
        elif removed and not kept:
            issues.append("citation_misleading")
        pairs = SUP.conflicts([q.quote for q in kept])
        if pairs:
            issues.append("citations_conflict")
        return kept, issues

    def drop(self, reason: str) -> None:
        self.report.items_dropped += 1
        self.report.note(reason)

    def name_in_quote(self, name: str, refs: list[QuoteRef]) -> bool:
        n = _norm(name)
        return bool(n) and any(n in _norm(q.quote) for q in refs)


CONCEPTS = {"gross_margin": ("gross margin", "margin"), "contribution_margin": ("contribution",),
            "cac": ("cac", "acquisition cost", "acquisition"), "aov": ("aov", "order value", "basket"),
            "orders_per_customer": ("orders per customer", "order frequency", "orders"),
            "repeat_rate": ("repeat", "retention", "buy again"), "marketing_to_revenue": ("marketing",),
            "period_gp_per_customer": ("gross profit per customer", "per customer"),
            "period_gp_per_customer_to_cac": ("gross profit per customer", "per customer", "payback"),
            "cac_payback_orders": ("payback",), "revenue_growth": ("growth", "grew", "grow"),
            "runway_months": ("runway",), "monthly_net_burn": ("burn",),
            "revenue": ("revenue", "sales"), "cogs": ("cogs", "cost of goods", "cost of sales"),
            "gross_profit": ("gross profit",), "marketing_spend": ("marketing",), "fulfillment_cost": ("fulfil",),
            "net_income": ("net income", "net loss", "loss", "profit"), "cash_balance": ("cash",),
            "new_customers": ("new customer", "customers"), "active_customers": ("active", "customers"),
            "repeat_customers": ("repeat",), "orders": ("orders",)}


def _concept_ids(item_id: str) -> tuple[str, ...]:
    """Concept words for a metric id (M-<name>-<period>); () for other ids (no check)."""
    if item_id.startswith("M-"):
        name = item_id[2:].rsplit("-", 1)[0]
        while name and name not in CONCEPTS and "-" in name:
            name = name.rsplit("-", 1)[0]
        return CONCEPTS.get(name, ())
    return ()


def statement_numbers(s: Optional[Statement]) -> set[Decimal]:
    return set(N.numbers_in(s.text)) if s else set()
