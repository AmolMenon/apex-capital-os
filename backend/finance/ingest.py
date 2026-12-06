"""Pure ingestion pipeline: file bytes → tables, facts, issues (no database)."""
from __future__ import annotations

from typing import Optional

from finance import extract as X
from finance import normalise as NZ
from finance import taxonomy as T
from finance.policy import DEFAULT, DEFAULT_STATUS, NormalisationPolicy

SUPPORTED = ("xlsx", "csv")


def run(data: bytes, fmt: str, ctx: NZ.DocContext, policy: NormalisationPolicy = DEFAULT,
        policy_status: str = DEFAULT_STATUS, analyst: Optional[dict[str, T.Mapping]] = None) -> NZ.Result:
    if fmt == "xlsx":
        sheets = X.read_xlsx(data)
    elif fmt == "csv":
        sheets = X.read_csv(data, name=ctx.filename)
    else:
        raise X.ExtractError("UNSUPPORTED_FORMAT")
    tables = {s.name: X.find_tables(s) for s in sheets}
    return NZ.normalise(sheets, tables, ctx, policy, policy_status, analyst)
