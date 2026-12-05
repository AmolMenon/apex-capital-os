"""Report whether APIFY_TOKEN is configured on this machine and the Apify budget state.

Prints only booleans and the configured budget. Never the token, its length or any part
of it. Makes no network request.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from consumer_intel.apify import credentials  # noqa: E402
from consumer_intel.apify.ledger import monthly_budget  # noqa: E402
from core.config import settings  # noqa: E402

if __name__ == "__main__":
    print(json.dumps({"apify_token_configured": credentials.status()["configured"],
                      "monthly_budget_usd": monthly_budget(),
                      "budget_verified_at": settings.APIFY_BUDGET_VERIFIED_AT,
                      "runs_blocked": monthly_budget() <= 0 or not credentials.status()["configured"]}))
