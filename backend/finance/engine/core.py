"""Calculation provenance shared by every deterministic engine.

A `Calc` is the only way an engine reports a number. It carries the inputs (each with its source), the formula, the
formula version, the assumptions, period and currency, a timestamp and a validation status. LLMs may explain a
Calc; they never produce one.

Money is `Decimal`. Rates and return metrics that need iterative root finding (IRR, XIRR) are computed in float
with a stated tolerance and reported rounded; their Calc records the method.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Any, Optional

ENGINE_VERSION = "apex-fin-engine-1.0.0"


class EngineInputError(ValueError):
    """Inputs that cannot produce a meaningful result (the caller reports it; nothing is guessed)."""


def D(v, field_name: str = "value") -> Decimal:
    if isinstance(v, Decimal):
        return v
    if v is None or isinstance(v, bool):
        raise EngineInputError(f"{field_name} is required")
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise EngineInputError(f"{field_name}: {v!r} is not a number")


def q(v: Optional[Decimal], places: int = 2) -> Optional[Decimal]:
    if v is None:
        return None
    return v.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_EVEN)


def plain(v):
    """JSON-safe rendering: Decimals become strings (exact), datetimes ISO strings."""
    if isinstance(v, Decimal):
        s = format(v, "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return s if s not in ("-0", "") else "0"
    if isinstance(v, datetime):
        return v.isoformat()
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [plain(x) for x in v]
    return v


@dataclass
class Input:
    name: str
    value: Any
    source: dict = field(default_factory=lambda: {"type": "analyst_input"})   # fin_fact | statement | assumption |
    #                                                                           analyst_input | calculation

    def as_dict(self) -> dict:
        return {"name": self.name, "value": plain(self.value), "source": self.source}


@dataclass
class Calc:
    metric: str
    value: Any                                   # Decimal, float, list or dict; None when unavailable
    unit: str                                    # currency | ratio | pct | months | multiple | count | rate | table
    formula: str
    inputs: list[Input] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    period: Optional[str] = None
    currency: Optional[str] = None
    formula_version: str = "1"
    status: str = "valid"                        # valid | warning | unavailable | invalid
    issues: list[str] = field(default_factory=list)
    method: Optional[str] = None
    computed_at: str = field(default_factory=lambda: datetime.now(timezone.utc).replace(tzinfo=None).isoformat())

    def as_dict(self) -> dict:
        return {"metric": self.metric, "value": plain(self.value), "unit": self.unit, "formula": self.formula,
                "formula_version": self.formula_version, "engine_version": ENGINE_VERSION,
                "inputs": [i.as_dict() for i in self.inputs], "assumptions": list(self.assumptions),
                "period": self.period, "currency": self.currency, "method": self.method,
                "validation": {"status": self.status, "issues": list(self.issues)}, "computed_at": self.computed_at}


def unavailable(metric: str, unit: str, formula: str, reason: str, **kw) -> Calc:
    return Calc(metric=metric, value=None, unit=unit, formula=formula, status="unavailable", issues=[reason], **kw)


def safe_div(n: Optional[Decimal], d: Optional[Decimal]) -> Optional[Decimal]:
    if n is None or d is None or d == 0:
        return None
    return n / d
