"""Compare one Apex IC report with the structured extraction of the original memo. Local only: reads the IC
report from the local database, writes the comparison to --out, sends nothing anywhere.

    cd backend && python -m scripts.memo_compare --report <ic-report public id> \
        --memo /path/outside/repo/memo_extraction.yaml --out /path/outside/repo/validation_out

Keep the memo extraction and the output OUTSIDE the repository: they describe a real deal.
"""
from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path

import yaml


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", required=True, help="IC report public id (the id shown in the report URL/API)")
    ap.add_argument("--memo", required=True, help="memo extraction YAML (docs/validation/memo_extraction_template.yaml)")
    ap.add_argument("--out", required=True, help="output directory, outside the repository")
    ap.add_argument("--tolerance", default="0.02", help="relative difference counted as agreement (default 0.02)")
    args = ap.parse_args(argv)

    repo = Path(__file__).resolve().parents[2]
    for p in (Path(args.memo), Path(args.out)):
        if repo in p.resolve().parents or p.resolve() == repo:
            print(f"refusing: {p} is inside the repository; keep real-deal material outside it", file=sys.stderr)
            return 2
    memo = yaml.safe_load(Path(args.memo).read_text())
    if not (memo.get("deal") or {}).get("authorisation_ref") or (memo.get("deal") or {}).get("sanitised") is not True:
        print("refusing: deal.authorisation_ref must be recorded and deal.sanitised must be true", file=sys.stderr)
        return 2

    from db.database import SessionLocal
    from db.models import ICReport
    from validation.memo_compare import compare, render

    db = SessionLocal()
    try:
        r = db.query(ICReport).filter_by(public_id=args.report).first()
        if r is None:
            print("no IC report with that id in the local database", file=sys.stderr)
            return 1
        if r.status not in ("complete", "incomplete"):
            print(f"report status is {r.status}; wait until it is complete", file=sys.stderr)
            return 1
        result = compare(r.pack, r.recommendation, memo, Decimal(args.tolerance))
    finally:
        db.close()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "comparison.json").write_text(json.dumps(result, indent=2, default=str))
    (out / "comparison.md").write_text(render(result))
    print(json.dumps(result["summary"], indent=2))
    print(f"written: {out / 'comparison.md'} and comparison.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
