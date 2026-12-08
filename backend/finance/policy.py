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
  tax_attestations        analyst attestations of the tax treatment of revenue lines whose source does not state it,
                          per document: {document_key: "excl_gst"}. Applied only where neither the row nor the table
                          states a treatment (never over a stated or conflicting one); the fact is flagged
                          TAX_ATTESTED. Only "excl_gst" (stated net of GST / indirect taxes) can be attested: revenue
                          including GST must not be treated as net revenue, so it stays unknown and unavailable.
                          Omitted from the body when empty, so existing policy hashes are unchanged.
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
ATTESTABLE_TAX = ("excl_gst",)


@dataclass(frozen=True)
class NormalisationPolicy:
    fiscal_year_end_month: int = 3
    fy_label_convention: str = "end_year"
    bare_year: str = "ambiguous"
    default_currency: Optional[str] = None
    count_scale_from_table: bool = False
    taxonomy_version: str = TAXONOMY_VERSION
    tax_attestations: tuple = ()        # ((document_key, treatment), ...), sorted; see the module docstring

    def __post_init__(self):
        if not 1 <= self.fiscal_year_end_month <= 12:
            raise ValueError("fiscal_year_end_month must be 1..12")
        if self.fy_label_convention != "end_year":
            raise ValueError("only the end_year FY label convention is supported")
        if self.bare_year not in BARE_YEAR:
            raise ValueError(f"bare_year must be one of {BARE_YEAR}")
        if self.default_currency is not None and (len(self.default_currency) != 3 or not self.default_currency.isupper()):
            raise ValueError("default_currency must be an ISO 4217 code")
        for key, treatment in self.tax_attestations:
            if not key or treatment not in ATTESTABLE_TAX:
                raise ValueError(f"a tax attestation needs a document and a treatment in {ATTESTABLE_TAX}")

    def attested_tax(self, document_key: str) -> Optional[str]:
        return dict(self.tax_attestations).get(document_key)

    @property
    def calendar(self) -> Calendar:
        return Calendar(self.fiscal_year_end_month, self.bare_year)

    def body(self) -> dict:
        b = asdict(self)
        if self.tax_attestations:
            b["tax_attestations"] = dict(self.tax_attestations)
        else:
            del b["tax_attestations"]      # keeps the hash of every policy without attestations unchanged
        return b

    def sha256(self) -> str:
        return hashlib.sha256(json.dumps(self.body(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @classmethod
    def from_body(cls, body: dict) -> "NormalisationPolicy":
        known = {k: body[k] for k in cls.__dataclass_fields__ if k in body}
        if "tax_attestations" in known:
            known["tax_attestations"] = tuple(sorted((known["tax_attestations"] or {}).items()))
        return cls(**known)


DEFAULT = NormalisationPolicy()
DEFAULT_STATUS = "placeholder"
