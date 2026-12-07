"""The seven synthetic sector packs used by the platform demo (tests/support/platform_demo.py) stay valid inputs:
each MIS workbook parses into facts without material issues, the overview is a real DOCX, the cap-table and exit
models are accepted by the engine, and the bottom-up market sizing tests management's TAM claim the way the
example reports in docs/examples/ic_reports say it does. Pure: no database, no network. Fictional data only."""
from __future__ import annotations

import io
import zipfile
from decimal import Decimal

import pytest

from finance import ingest
from finance import normalise as NZ
from finance.engine import captable, market
from tests.support import sector_packs as SP


@pytest.mark.parametrize("p", SP.PACKS, ids=[p.key for p in SP.PACKS])
def test_pack_inputs_are_valid(p):
    assert "(synthetic)" in p.company
    res = ingest.run(SP.mis(p), "xlsx", NZ.DocContext(f"{p.key}-mis", f"{p.key}_MIS.xlsx", "record"))
    metrics = {f.line_item for f in res.facts}
    assert {"net_revenue", "cash"} <= metrics, sorted(metrics)
    assert not [i for i in res.issues if i.severity == "material"], [(i.code, i.location) for i in res.issues]

    with zipfile.ZipFile(io.BytesIO(SP.narrative(p))) as z:
        assert "word/document.xml" in z.namelist()

    table = captable.parse_cap_table(SP.cap_table(p)["cap_table"])
    assert sum(h.shares for h in table.holdings) + table.pool_unallocated == 10_000_000
    ex = SP.exit_returns(p)
    assert sum(Decimal(s["probability"]) for s in ex["exit_scenarios"]) == 1

    sizing = SP.market_sizing(p)
    calcs = {c.metric: c for c in market.bottom_up(sizing)}
    tam = Decimal(str(calcs["tam_bottom_up"].value))
    check = market.challenge(sizing["claims"][0], tam=tam, sam=None, currency="INR", period="2026")
    ratio = Decimal(str(check.value["ratio"]))
    # every pack but subscription claims a market well above the bottom-up estimate; subscription is within tolerance
    if p.key == "subscription":
        assert check.status != "warning" and ratio < Decimal("1.5")
    else:
        assert check.status == "warning" and ratio > Decimal("2")
