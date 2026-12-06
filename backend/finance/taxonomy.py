"""Consumer line-item taxonomy (version-stamped) and label → (line item, dimension) mapping.

Mapping is deliberately conservative: a label maps only through an exact alias (after
normalisation), an alias plus a recognised channel qualifier, or a section header followed by a
channel row. Anything else is ``unmapped`` and listed for the analyst; it is never mapped by
similarity. Analyst mappings (fin_label_mappings) take precedence over the taxonomy and are
versioned.

unit_kind: currency | count | ratio | days.   nature: flow (over a period) | stock (at a date).
role: revenue | revenue_deduction | cost | profit | asset | liability | equity | cash | cash_flow |
      count | ratio.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

TAXONOMY_VERSION = "consumer-1.0.0"


@dataclass(frozen=True)
class LineItem:
    id: str
    unit_kind: str
    nature: str
    role: str
    aliases: tuple[str, ...]
    tax_relevant: bool = False      # revenue-type items whose GST treatment must be stated


def _li(id_, unit, nature, role, *aliases, tax=False):
    return LineItem(id_, unit, nature, role, tuple(aliases), tax)


LINE_ITEMS: tuple[LineItem, ...] = (
    # revenue waterfall
    _li("gmv", "currency", "flow", "revenue", "gmv", "gross merchandise value", "gmv list price", "gmv at list price",
        tax=True),
    _li("gross_sales", "currency", "flow", "revenue", "gross sales", "gross revenue", tax=True),
    _li("discounts", "currency", "flow", "revenue_deduction", "discounts", "discount", "trade discounts"),
    _li("cancellations", "currency", "flow", "revenue_deduction", "cancellations", "cancelled orders value",
        "cancellation"),
    _li("rto_value", "currency", "flow", "revenue_deduction", "rto", "rto value", "return to origin",
        "returned to origin"),
    _li("returns", "currency", "flow", "revenue_deduction", "returns", "customer returns", "sales returns",
        "returns and refunds", "refunds"),
    _li("trade_schemes", "currency", "flow", "revenue_deduction", "trade schemes", "schemes", "trade promotions"),
    _li("net_revenue", "currency", "flow", "revenue", "net revenue", "revenue", "revenue from operations",
        "net sales", "net revenue from operations", "total revenue from operations", tax=True),
    _li("other_income", "currency", "flow", "revenue", "other income"),
    # cost of goods and gross profit
    _li("cogs", "currency", "flow", "cost", "cogs", "cost of goods sold", "cost of sales", "cost of revenue",
        "cost of materials consumed", "material cost"),
    _li("returns_writeoff", "currency", "flow", "cost", "returns write off", "write off on returns",
        "unsaleable returns write off"),
    _li("gross_profit", "currency", "flow", "profit", "gross profit", "gross margin amount", "cm1"),
    # variable / channel costs
    _li("packaging", "currency", "flow", "cost", "packaging", "packaging cost", "secondary packaging"),
    _li("outbound_shipping", "currency", "flow", "cost", "forward shipping", "outbound shipping", "shipping",
        "freight outward", "outward freight", "delivery charges", "logistics"),
    _li("rto_shipping", "currency", "flow", "cost", "rto reverse shipping", "rto shipping", "rto charges",
        "rto logistics"),
    _li("return_shipping", "currency", "flow", "cost", "return reverse shipping", "reverse shipping",
        "reverse logistics", "return shipping"),
    _li("fulfilment", "currency", "flow", "cost", "fulfilment", "fulfillment", "pick pack and warehousing",
        "pick-pack and warehousing", "warehousing", "pick and pack", "fulfilment cost", "fulfillment cost"),
    _li("payment_gateway", "currency", "flow", "cost", "payment gateway charges", "payment gateway fees",
        "pg charges", "gateway charges"),
    _li("cod_charges", "currency", "flow", "cost", "cod charges", "cod fees", "cash on delivery charges",
        "cod remittance charges"),
    _li("marketplace_commission", "currency", "flow", "cost", "marketplace commission",
        "platform commission"),
    _li("marketplace_fees", "currency", "flow", "cost", "closing fees", "closing fee", "fixed fees",
        "platform fees", "marketplace fees", "fulfilment fees", "returns processing fees"),
    _li("contribution_margin_2", "currency", "flow", "profit", "cm2", "contribution margin 2",
        "contribution after variable costs"),
    _li("marketing", "currency", "flow", "cost", "marketing", "marketing spend", "advertisement",
        "advertising", "advertising and promotion", "advertisement and sales promotion", "a and p"),
    _li("performance_marketing", "currency", "flow", "cost", "performance marketing", "paid marketing",
        "digital marketing"),
    _li("brand_marketing", "currency", "flow", "cost", "brand marketing", "brand spends", "brand spend"),
    _li("platform_ads", "currency", "flow", "cost", "marketplace ads", "platform ads", "sponsored ads",
        "visibility fees"),
    _li("contribution_margin_3", "currency", "flow", "profit", "cm3", "contribution margin 3",
        "contribution margin", "contribution after marketing"),
    # opex and below
    _li("employee_costs", "currency", "flow", "cost", "employee costs", "employee benefits expense",
        "employee benefit expenses", "salaries", "salaries and wages", "staff costs"),
    _li("rent", "currency", "flow", "cost", "rent", "rent expense", "lease rentals"),
    _li("other_opex", "currency", "flow", "cost", "other expenses", "other operating expenses", "g and a",
        "general and administrative"),
    _li("ebitda", "currency", "flow", "profit", "ebitda", "operating ebitda"),
    _li("depreciation", "currency", "flow", "cost", "depreciation", "depreciation and amortisation",
        "depreciation and amortization", "d and a"),
    _li("finance_costs", "currency", "flow", "cost", "finance costs", "interest expense"),
    _li("tax_expense", "currency", "flow", "cost", "tax expense", "income tax"),
    _li("net_income", "currency", "flow", "profit", "net income", "net profit", "profit after tax", "pat",
        "net loss", "profit loss for the year", "profit for the year", "loss for the year"),
    # balance sheet
    _li("cash", "currency", "stock", "cash", "cash and cash equivalents", "cash and bank balances",
        "cash and bank", "cash", "closing cash", "closing cash balance", "cash balance", "bank balance",
        "cash at the end of the year"),
    _li("receivables", "currency", "stock", "asset", "trade receivables", "receivables", "debtors",
        "sundry debtors", "accounts receivable"),
    _li("inventory", "currency", "stock", "asset", "inventories", "inventory", "stock in trade", "closing stock"),
    _li("payables", "currency", "stock", "liability", "trade payables", "payables", "creditors",
        "sundry creditors", "accounts payable"),
    _li("borrowings", "currency", "stock", "liability", "borrowings", "debt", "total debt", "loans"),
    _li("total_equity", "currency", "stock", "equity", "total equity", "shareholders funds", "net worth"),
    _li("total_assets", "currency", "stock", "asset", "total assets"),
    # cash flow statement
    _li("cfo", "currency", "flow", "cash_flow", "net cash from operating activities",
        "net cash used in operating activities", "cash flow from operations", "operating cash flow", "cfo",
        "net cash flow from operating activities"),
    _li("capex", "currency", "flow", "cash_flow", "capex", "capital expenditure",
        "purchase of property plant and equipment", "purchase of fixed assets"),
    _li("cfi", "currency", "flow", "cash_flow", "net cash from investing activities",
        "net cash used in investing activities"),
    _li("cff", "currency", "flow", "cash_flow", "net cash from financing activities",
        "net cash used in financing activities"),
    _li("equity_raised", "currency", "flow", "cash_flow", "proceeds from issue of shares", "equity raised",
        "proceeds from issue of equity"),
    _li("lease_payments", "currency", "flow", "cash_flow", "lease payments", "payment of lease liabilities"),
    _li("opening_cash", "currency", "stock", "cash", "opening cash", "opening cash balance",
        "cash at the beginning of the year"),
    # operating counts
    _li("orders_placed", "count", "flow", "count", "orders placed", "total orders", "order count"),
    _li("orders_cancelled", "count", "flow", "count", "orders cancelled", "cancelled orders"),
    _li("orders_dispatched", "count", "flow", "count", "orders dispatched", "orders shipped", "dispatched orders"),
    _li("orders_rto", "count", "flow", "count", "rto orders", "orders rto"),
    _li("orders_delivered", "count", "flow", "count", "orders delivered", "delivered orders"),
    _li("orders_returned", "count", "flow", "count", "orders returned", "returned orders"),
    _li("new_customers", "count", "flow", "count", "new customers", "new customers acquired", "first time customers"),
    _li("active_customers", "count", "flow", "count", "active customers", "unique customers", "transacting customers"),
    _li("repeat_customers", "count", "flow", "count", "repeat customers", "returning customers"),
    _li("units_sold", "count", "flow", "count", "units sold", "quantity sold"),
    _li("units_returned", "count", "flow", "count", "units returned", "returned units"),
    _li("sell_through_units", "count", "flow", "count", "sell through units", "sell-through units",
        "secondary sales units"),
    _li("headcount", "count", "stock", "count", "headcount", "employees", "number of employees"),
    _li("stores", "count", "stock", "count", "stores", "number of stores", "retail doors", "doors"),
    _li("skus", "count", "stock", "count", "skus", "number of skus", "active skus"),
    # stated ratios (kept as reported; never used to override calculated values)
    _li("gross_margin_pct", "ratio", "flow", "ratio", "gross margin", "gross margin percent"),
    _li("repeat_rate_pct", "ratio", "flow", "ratio", "repeat rate", "repeat purchase rate"),
    _li("aov", "currency", "flow", "ratio", "aov", "average order value"),
)
BY_ID = {li.id: li for li in LINE_ITEMS}

CHANNELS: dict[str, str] = {
    "d2c": "d2c", "direct to consumer": "d2c", "website": "d2c", "own website": "d2c", "app": "d2c",
    "own app": "d2c", "website and app": "d2c", "d2c website and app": "d2c", "brand website": "d2c",
    "marketplace": "marketplace", "marketplaces": "marketplace", "e commerce marketplaces": "marketplace",
    "quick commerce": "quick_commerce", "q commerce": "quick_commerce", "qcom": "quick_commerce",
    "modern trade": "modern_trade", "mt": "modern_trade",
    "general trade": "general_trade", "gt": "general_trade", "distributors": "general_trade",
    "distribution": "general_trade",
    "export": "export", "exports": "export", "international": "export",
    "offline retail": "offline_retail", "retail stores": "offline_retail", "own stores": "offline_retail",
    "ebos": "offline_retail", "stores": "offline_retail", "offline": "offline_retail",
}

_ALIASES: dict[str, str] = {}
for _li_ in LINE_ITEMS:
    for _a in _li_.aliases:
        if _a in _ALIASES and _ALIASES[_a] != _li_.id:  # pragma: no cover - guarded by a unit test
            raise ValueError(f"duplicate alias {_a}")
        _ALIASES[_a] = _li_.id

_PAREN = re.compile(r"\([^)]*\)|\[[^\]]*\]")
_NOTE_MARK = re.compile(r"(\*+|\^+|†|‡|#\d*|\bnote\s*\d+\b)")


def normalise_label(label: str) -> str:
    s = str(label or "").lower().replace("&", " and ").replace("/", " ").replace("_", " ")
    s = _NOTE_MARK.sub(" ", s)
    s = re.sub(r"^(?:less|add|minus|plus)\s*[:\-]?\s*", "", s.strip())
    s = re.sub(r"^[\(\[]?\s*[a-z0-9ivx]{1,3}\s*[\)\].]\s+", "", s)     # "(a) ", "1. ", "iv) "
    s = re.sub(r"[‘’'`\"]", "", s)
    s = re.sub(r"[^\w%\s\-.]", " ", s)
    s = s.replace("-", " ")
    s = " ".join(s.split()).strip(" .:")
    return s


def label_qualifiers(label: str) -> str:
    """The parenthetical parts of a label ("Revenue (₹ lakh)") — scanned for row-level hints."""
    return " ".join(_PAREN.findall(str(label or "")))


_UNIT_WORDS = re.compile(
    r"^(₹|rs\.?|inr|usd|us\$|\$|eur|in|lakhs?|lacs?|crores?|crs?|mn|million|bn|'000|’000|000s|thousands?|"
    r"incl\.?|excl\.?|including|excluding|inclusive|exclusive|of|net|gross|gst|ex|%|no\.?|nos\.?|count|units?|"
    r"number|days|x|times|amount|amounts|values?|figures?|,|;|-|–|/|\.)$", re.I)


def parenthetical_is_unit_only(label: str) -> bool:
    """True when every parenthetical in the label only states units, scale, currency or tax
    ("Revenue (₹ lakh)", "Orders (no.)"); a qualifying phrase ("(before schemes)") is not stripped."""
    for part in _PAREN.findall(str(label or "")):
        words = re.findall(r"₹|'000|’000|\$|%|[\w.$]+|[,;/\-–]", part[1:-1])
        if not words or not all(_UNIT_WORDS.match(w) for w in words):
            return False
    return True


@dataclass(frozen=True)
class Mapping:
    line_item: Optional[str]
    dimension_kind: Optional[str] = None     # channel | None
    dimension_value: Optional[str] = None    # as labelled, e.g. "Marketplace M1"
    channel_type: Optional[str] = None       # d2c | marketplace | ...
    method: str = "unmapped"                 # alias | alias+channel | section+channel | analyst | ignored
    is_total: bool = False


_EXACT_ONLY = {"app", "mt", "gt", "stores", "offline", "international", "distribution"}


def _channel(text: str) -> Optional[str]:
    """Channel type of a label: exact name, or a multi-letter channel name followed by a qualifier
    ("Marketplace M1", "D2C website"). Short abbreviations only match exactly."""
    if text in CHANNELS:
        return CHANNELS[text]
    for key in sorted(CHANNELS, key=len, reverse=True):
        if key not in _EXACT_ONLY and text.startswith(key + " "):
            return CHANNELS[key]
    return None


def map_label(label: str, section: Optional[str] = None) -> Mapping:
    """Map a row label using the taxonomy (analyst mappings are applied by the caller first)."""
    if not parenthetical_is_unit_only(label):
        norm = normalise_label(label)          # a qualifier like "(before scheme reclassification)" stays
    else:
        norm = normalise_label(_PAREN.sub(" ", str(label or "")))
    if not norm:
        return Mapping(None)
    if norm in _ALIASES:
        return Mapping(_ALIASES[norm], method="alias")
    if norm in ("total", "grand total") and section:
        return Mapping(section, method="section+total", is_total=True)
    # "<item> - <channel>", "<item>: <channel>"
    for sep in (" - ", ": ", " – "):
        raw = " ".join(str(label).lower().split())
        if sep in raw:
            a, b = (normalise_label(x) for x in raw.split(sep, 1))
            if a in _ALIASES and _channel(b):
                return Mapping(_ALIASES[a], "channel", _clean_dim(label, sep, 1), _channel(b), "alias+channel")
            if b in _ALIASES and _channel(a):
                return Mapping(_ALIASES[b], "channel", _clean_dim(label, sep, 0), _channel(a), "alias+channel")
    # "<channel> <item>" / "<item> <channel>"
    words = norm.split(" ")
    for i in range(1, len(words)):
        head, tail = " ".join(words[:i]), " ".join(words[i:])
        if tail in _ALIASES and _channel(head) and BY_ID[_ALIASES[tail]].role in ("revenue", "cost", "count"):
            orig = " ".join(_PAREN.sub(" ", str(label)).split()).split(" ")
            return Mapping(_ALIASES[tail], "channel", " ".join(orig[:i]), _channel(head), "alias+channel")
    # a channel row under a section header ("Net revenue" then "Marketplace M1")
    if section and _channel(norm):
        return Mapping(section, "channel", " ".join(str(label).split()), _channel(norm), "section+channel")
    return Mapping(None)


def _clean_dim(label: str, sep: str, idx: int) -> str:
    parts = " ".join(str(label).split()).split(sep.strip(), 1) if sep.strip() else [label]
    return parts[idx].strip(" :-–") if len(parts) > 1 else str(label).strip()


def section_item(label: str) -> Optional[str]:
    """A label-only row that opens a section ("Revenue by channel", "Net revenue")."""
    norm = normalise_label(_PAREN.sub(" ", str(label or "")))
    norm = re.sub(r"\b(by|per)\s+(channel|channels|platform|segment)s?\b", "", norm).strip()
    norm = re.sub(r"\b(channel|channel wise|channelwise)\b", "", norm).strip()
    return _ALIASES.get(" ".join(norm.split()))
