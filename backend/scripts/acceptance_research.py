"""Prepare the research precondition of frontend/e2e/research.spec.ts on a local instance (offline, synthetic).

After scripts/acceptance_e2e.py has built the acceptance case, this makes one offline research run on its deal
(the synthetic fixture pack, offline connector only: no network, no cost) and rejects one source, with a reason.

    python -m scripts.acceptance_research --api http://127.0.0.1:8000 --session <session file from acceptance_e2e>
"""
from __future__ import annotations

import argparse
import json
import sys

import requests


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--session", required=True, help="session file written by scripts/acceptance_e2e.py")
    a = ap.parse_args()
    with open(a.session) as f:
        s = json.load(f)
    http = requests.Session()
    tok = http.post(f"{a.api}/api/v1/auth/login", data={"username": s["email"], "password": s["password"]},
                    timeout=30)
    tok.raise_for_status()
    http.headers["Authorization"] = f"Bearer {tok.json()['access_token']}"
    did = s["deal_id"]
    r = http.post(f"{a.api}/api/v2/decisions/{did}/research-runs", timeout=120,
                  json={"connector": "offline_fixture", "query": {"fixture": "brightleaf_synthetic"}, "max_items": 20})
    if r.status_code != 201:
        print(f"research run refused: {r.status_code} {r.text[:300]}")
        return 1
    run = r.json()
    print(f"research run {run['id']}: {run['status']}, counts {run['counts']}")
    sources = http.get(f"{a.api}/api/v2/decisions/{did}/research-sources", timeout=30).json()["items"]
    unreviewed = [x for x in sources if not x.get("review") and x.get("status") == "stored"]
    target = next((x for x in unreviewed if x.get("source_type") == "news"), None) or next(iter(unreviewed), None)
    if target is None:
        print("no source to reject")
        return 1
    r = http.post(f"{a.api}/api/v2/research-sources/{target['id']}/review", timeout=30,
                  json={"action": "rejected", "reason": "Synthetic acceptance: unreliable secondary report"})
    print(f"rejected source {target['id']}: HTTP {r.status_code}")
    return 0 if r.status_code in (200, 201) else 1


if __name__ == "__main__":
    sys.exit(main())
