"""Deterministic document-type classification for the data room.

Rules only, no model: weighted keyword evidence from the filename (strong) and the extracted text (weaker), with the
file format as a tie-breaker. The output always carries the rules that fired, so a reviewer sees why, and an analyst
can override it (the override is stored separately and wins). Low-evidence documents are classified "other" with
low confidence rather than guessed.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

CLASSIFIER_VERSION = "doc-type-rules-1"

DOC_TYPES = {
    "audited_financials": "Audited financial statements",
    "management_accounts": "Management accounts / MIS",
    "financial_model": "Financial model / projections",
    "cap_table": "Cap table / shareholding",
    "pitch_deck": "Pitch deck / company presentation",
    "legal_agreement": "Legal agreement / term sheet",
    "customer_data": "Customer, order or cohort data",
    "bank_statement": "Bank statement",
    "tax_compliance": "Tax and statutory compliance",
    "market_research": "Market research / third-party report",
    "operations": "Operations, product or supply chain",
    "team_hr": "Team, HR and organisation",
    "other": "Other",
}

# (doc_type, rule id, pattern, weight). Filename patterns are matched on the normalised filename; text patterns on
# the first part of the extracted text.
FILENAME_RULES = [
    ("audited_financials", "fn_audited", r"\baudit(ed)?\b|\bannual report\b|\bstatutory\b.*\bfs\b|\bfinancial statements?\b", 6),
    ("management_accounts", "fn_mis", r"\bmis\b|\bmanagement accounts?\b|\bmonthly (p ?& ?l|pnl|report)\b|\bchannel p ?& ?l\b|\bpnl\b|\bp&l\b", 5),
    ("financial_model", "fn_model", r"\b(financial )?model\b|\bprojections?\b|\bforecast\b|\bbudget\b|\bbusiness plan\b", 5),
    ("cap_table", "fn_cap", r"\bcap ?table\b|\bshareholding\b|\besop\b", 7),
    ("pitch_deck", "fn_deck", r"\bdeck\b|\bpitch\b|\bteaser\b|\binvestor presentation\b|\bim\b|\bcompany presentation\b", 6),
    ("legal_agreement", "fn_legal", r"\bsha\b|\bssa\b|\bterm ?sheet\b|\bagreement\b|\bnda\b|\barticles\b|\baoa\b|\bmoa\b|\bcontract\b", 7),
    ("customer_data", "fn_customer", r"\borders?\b|\bcohorts?\b|\bcustomers?\b|\bretention\b|\btransactions?\b|\bsales register\b", 5),
    ("bank_statement", "fn_bank", r"\bbank statement\b|\bstatement of account\b", 7),
    ("tax_compliance", "fn_tax", r"\bgst\b|\bgstr\b|\btds\b|\bitr\b|\bincome tax\b|\broc\b|\bcompliance\b", 6),
    ("market_research", "fn_market", r"\bmarket (research|study|report|sizing)\b|\bindustry report\b|\bconsumer survey\b|\bredseer\b|\bnielsen\b", 6),
    ("operations", "fn_ops", r"\binventory\b|\bsku\b|\bsupply chain\b|\bwarehouse\b|\bvendor\b|\bproduct roadmap\b", 4),
    ("team_hr", "fn_team", r"\borg ?chart\b|\bpayroll\b|\bheadcount\b|\bteam\b|\bemployees?\b|\bcvs?\b", 4),
]
TEXT_RULES = [
    ("audited_financials", "tx_auditor", r"independent auditor'?s report|true and fair view|basis for opinion|"
                                         r"standards on auditing", 6),
    ("audited_financials", "tx_statements", r"balance sheet as at|statement of profit and loss|cash flow statement", 3),
    ("management_accounts", "tx_mis", r"contribution margin|\bcm1\b|\bcm2\b|\bcm3\b|\bgmv\b|\bmis\b|unaudited", 2),
    ("financial_model", "tx_projection", r"\bprojected\b|\bforecast\b|\bfy2[7-9]e?\b|\bfy3\de?\b|\bassumptions?\b|\bbase case\b", 2),
    ("cap_table", "tx_cap", r"fully diluted|\bshareholders?\b.*\bshares\b|\bpreference shares\b|\bcompulsorily convertible|"
                            r"\bccps\b|\besop pool\b", 4),
    ("pitch_deck", "tx_deck", r"\bthe problem\b|\bour solution\b|\bmarket opportunity\b|\bthe ask\b|\buse of funds\b|"
                              r"\bwhy now\b|\btraction\b", 3),
    ("legal_agreement", "tx_legal", r"\bwhereas\b|\bhereinafter\b|\bindemnif|\bgoverning law\b|\bin witness whereof\b|"
                                    r"\bliquidation preference\b|\banti-dilution\b|\bdrag[- ]along\b", 4),
    ("customer_data", "tx_orders", r"\border id\b|\border date\b|\bcustomer id\b|\bcohort\b|\bpincode\b|\bsku\b.*\bqty\b", 3),
    ("bank_statement", "tx_bank", r"\bopening balance\b.*\bclosing balance\b|\bifsc\b|\bnarration\b|\bcheque\b", 4),
    ("tax_compliance", "tx_tax", r"\bgstin\b|\bgstr-?\d|\btax invoice\b|\bform 26as\b", 4),
    ("market_research", "tx_market", r"\btam\b|\bsam\b|\bsom\b|\bmarket size\b|\bcagr\b|\bsurvey respondents\b|\bsample size\b", 2),
    ("operations", "tx_ops", r"\bstock on hand\b|\bageing\b|\bfill rate\b|\blead time\b|\bpurchase order\b", 2),
    ("team_hr", "tx_team", r"\bdesignation\b|\bdate of joining\b|\bctc\b|\breporting to\b", 3),
]
FORMAT_PRIOR = {"pptx": ("pitch_deck", "fmt_pptx", 2), "csv": ("customer_data", "fmt_csv", 1)}
TEXT_SCAN_CHARS = 30_000


def _norm_filename(name: str) -> str:
    stem = re.sub(r"\.[a-z0-9]{2,5}$", "", (name or "").lower())
    return " ".join(re.sub(r"[_\-.()\[\]]+", " ", stem).split())


def classify(filename: str, fmt: Optional[str], texts: Iterable[str]) -> dict:
    fn = _norm_filename(filename)
    body = "\n".join(texts)[:TEXT_SCAN_CHARS].lower()
    scores: dict[str, int] = {}
    fired: dict[str, list[str]] = {}

    def add(t, rule, w):
        scores[t] = scores.get(t, 0) + w
        fired.setdefault(t, []).append(rule)

    for t, rule, pat, w in FILENAME_RULES:
        if re.search(pat, fn):
            add(t, rule, w)
    for t, rule, pat, w in TEXT_RULES:
        hits = len(re.findall(pat, body))
        if hits:
            add(t, rule, w * min(hits, 3))
    if fmt in FORMAT_PRIOR:
        add(*FORMAT_PRIOR[fmt])
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    if not ranked or ranked[0][1] < 4:
        return {"doc_type": "other", "label": DOC_TYPES["other"], "confidence": "low", "score": ranked[0][1] if ranked else 0,
                "rules": [], "alternatives": [{"doc_type": t, "score": s} for t, s in ranked[:3]],
                "method": "rules", "classifier_version": CLASSIFIER_VERSION}
    top, score = ranked[0]
    runner = ranked[1][1] if len(ranked) > 1 else 0
    if score >= 8 and score >= 2 * max(runner, 1):
        confidence = "high"
    elif score - runner >= 3:
        confidence = "medium"
    else:
        confidence = "low"
    return {"doc_type": top, "label": DOC_TYPES[top], "confidence": confidence, "score": score,
            "rules": fired[top], "alternatives": [{"doc_type": t, "score": s} for t, s in ranked[1:4]],
            "method": "rules", "classifier_version": CLASSIFIER_VERSION}
