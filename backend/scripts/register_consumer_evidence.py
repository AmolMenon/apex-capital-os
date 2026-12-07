"""Register a live consumer-evidence run file in the local evidence store (no database, no network).

    python -m scripts.register_consumer_evidence --evidence live_test_output/<run>.json --brand Moromaa

Prints the collection id, counts and checks only; record text and author handles stay in the store.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))


def main(argv=None) -> int:
    from consumer_intel.discovery import evidence_registry as ER

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--evidence", required=True)
    p.add_argument("--brand", required=True)
    p.add_argument("--query")
    p.add_argument("--store", help="evidence store directory (default: APEX_CI_EVIDENCE_DIR or data/consumer_evidence)")
    a = p.parse_args(argv)
    try:
        m = ER.register_run_evidence(a.evidence, brand=a.brand, query=a.query, store=a.store)
    except ER.EvidenceError as e:
        print(f"REFUSED: {e}")
        return 1
    print(json.dumps({k: m[k] for k in ("collection_id", "actor_id", "actor_run_id", "dataset_id", "counts",
                                        "url_check", "timestamp_check", "category_counts", "promotion_attention",
                                        "charges", "registered_at")}, indent=1))
    print(f"Stored in {ER.store_dir(a.store) / 'collections' / m['collection_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
