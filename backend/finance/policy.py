"""Normalisation policy: the deal-level settings ingestion needs, versioned and hashed.

The built-in default is a PLACEHOLDER (status ``placeholder``), not an approved setting: in
particular the fiscal year end (March, the usual Indian year end) must be confirmed for each deal.
Every fact records the policy version it was normalised under, and facts normalised under a
placeholder policy carry the ``PLACEHOLDER_POLICY`` flag.

Fields
  fiscal_year_end_month   1..12
  fy_label_convention     "end_year" (FY2025 = the fiscal year ending in 2025); the only one supported
  bare_year               ambiguous | fiscal_end_year | calendar   (how a bare "2025" header is read)
  default_currency        None or an ISO code applied when a table states no currency (recorded as
                          currency_source = "policy"); None by default, so a missing currency is an issue
  count_scale_from_table  False: a table-level scale ("₹ lakh") never scales counts unless the row says so
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Optional

from finance.periods import Calendar
from finance.taxonomy import TAXONOMY_VERSION

STATUSES = ("placeholder", "deal_setting")
BARE_YEAR = ("ambiguous", "fiscal_end_year", "calendar")


@dataclass(frozen=True)
class NormalisationPolicy:
    fiscal_year_end_month: int = 3
    fy_label_convention: str = "end_year"
    bare_year: str = "ambiguous"
    default_currency: Optional[str] = None
    count_scale_from_table: bool = False
    taxonomy_version: str = TAXONOMY_VERSION

    def __post_init__(self):
        if not 1 <= self.fiscal_year_end_month <= 12:
            raise ValueError("fiscal_year_end_month must be 1..12")
        if self.fy_label_convention != "end_year":
            raise ValueError("only the end_year FY label convention is supported")
        if self.bare_year not in BARE_YEAR:
            raise ValueError(f"bare_year must be one of {BARE_YEAR}")
        if self.default_currency is not None and (len(self.default_currency) != 3 or not self.default_currency.isupper()):
            raise ValueError("default_currency must be an ISO 4217 code")

    @property
    def calendar(self) -> Calendar:
        return Calendar(self.fiscal_year_end_month, self.bare_year)

    def body(self) -> dict:
        return asdict(self)

    def sha256(self) -> str:
        return hashlib.sha256(json.dumps(self.body(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @classmethod
    def from_body(cls, body: dict) -> "NormalisationPolicy":
        known = {k: body[k] for k in cls.__dataclass_fields__ if k in body}
        return cls(**known)


DEFAULT = NormalisationPolicy()
DEFAULT_STATUS = "placeholder"
