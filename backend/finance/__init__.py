"""Phase 2 deterministic financial engine (v2).

Step 2.1 scope: ingestion and normalisation only. The modules in this package are pure (no
database, network, LLM or clock) except ``finance.ingest_store``, the single persistence
boundary. Arithmetic is exact (``decimal.Decimal`` built from the source text); floats from
spreadsheet cells are converted through their shortest round-trip repr and never used in
arithmetic. Nothing here selects figures of record, reconciles or calculates metrics: those are
later steps (docs/PHASE2_DESIGN.md §14).

The Phase 2 test oracle (docs/phase2/reference_expected.py) must never be imported from here.
"""
ENGINE_VERSION = "finance-v2.1.1"   # 2.1.1: Excel error values and merged cells are reported
