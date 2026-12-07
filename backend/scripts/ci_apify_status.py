"""Report whether APIFY_TOKEN is configured on this machine and the Apify budget state.

Prints only booleans and the configured budget. Never the token, its length or any part
of it. Makes no network request.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from consumer_intel import collection_policy as CP  # noqa: E402
from consumer_intel.apify import credentials  # noqa: E402
from consumer_intel.apify.ledger import total_budget  # noqa: E402
from core.config import settings  # noqa: E402

if __name__ == "__main__":
    print(json.dumps({"apify_token_configured": credentials.status()["configured"],
                      "total_budget_usd": total_budget(),
                      "budget_approved_at": settings.APIFY_BUDGET_APPROVED_AT,
                      "runs_blocked": True if not CP.LEGACY_APIFY_LIVE_STARTS else (
                          total_budget() <= 0 or not credentials.status()["configured"]),
                      "live_collection": CP.legacy_apify_live_status()}))
