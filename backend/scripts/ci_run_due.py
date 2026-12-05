"""Run due consumer-intelligence subscriptions once (for a scheduler such as a cron job).

Inactive by design: only `active` subscriptions run, activation is refused while
CI_LIVE_COLLECTION is disabled, and the fetcher refuses every non-loopback host until
live collection is approved. Prints batch summaries (no content, no secrets).
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from consumer_intel.runner import run_due  # noqa: E402
from db.database import SessionLocal  # noqa: E402

if __name__ == "__main__":
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    for r in run_due(SessionLocal, limit=limit):
        print(json.dumps(r))
