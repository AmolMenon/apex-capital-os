"""Actor registry and collection safeguards (configuration, never business logic).

Actor IDs come from actors.json, overridable per key with APEX_APIFY_ACTOR_<KEY> or wholesale with
APEX_APIFY_ACTORS_FILE. Limits default to conservative values and are clamped to hard maxima that no
request or environment variable can exceed.
"""
from __future__ import annotations

import json
import os
import pathlib
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from typing import Optional

from consumer_intel.collection_policy import HARD_SPEND_CEILING_USD, DeclaredPricing

DEFAULT_FILE = pathlib.Path(__file__).with_name("actors.json")


@dataclass(frozen=True)
class ActorSpec:
    key: str
    actor_id: str
    purpose: str
    platform: str
    input_builder: str
    adapter: str
    max_items: int
    timeout_s: int
    memory_mb: int
    max_charge_usd: Decimal
    enabled: bool
    pricing: DeclaredPricing = DeclaredPricing(None, None, None)   # reviewed pricing declaration


def load_registry() -> tuple[dict[str, ActorSpec], dict[str, str]]:
    path = pathlib.Path(os.environ.get("APEX_APIFY_ACTORS_FILE") or DEFAULT_FILE)
    data = json.loads(path.read_text())
    out = {}
    for key, a in data["actors"].items():
        actor_id = os.environ.get(f"APEX_APIFY_ACTOR_{key.upper()}") or a["actor_id"]
        # A reviewed pricing declaration belongs to one Actor: an overridden Actor ID is unreviewed.
        pricing = DeclaredPricing.parse(a.get("pricing")) if actor_id == a["actor_id"] else DeclaredPricing(
            None, None, None)
        out[key] = ActorSpec(key, actor_id, a["purpose"], a["platform"], a["input_builder"], a["adapter"],
                             int(a["max_items"]), int(a["timeout_s"]), int(a["memory_mb"]),
                             Decimal(str(a["max_charge_usd"])), bool(a.get("enabled", True)), pricing)
    return out, dict(data.get("unsupported_sources", {}))


@dataclass(frozen=True)
class Limits:
    max_records_per_actor: int = 50
    max_concurrent_runs: int = 2
    max_runtime_s_per_run: int = 300
    max_total_runtime_s: int = 1800
    max_spend_per_collection_usd: Decimal = Decimal("2.00")
    max_spend_per_company_usd: Decimal = Decimal("5.00")
    max_collection_jobs: int = 12
    max_listings_per_brand: int = 3
    max_competitors: int = 2
    max_videos: int = 2
    max_reddit_queries: int = 2
    max_instagram_posts: int = 6
    max_job_attempts: int = 2

    def as_dict(self) -> dict:
        return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in asdict(self).items()}


HARD = Limits(max_records_per_actor=500, max_concurrent_runs=4, max_runtime_s_per_run=900, max_total_runtime_s=3600,
              max_spend_per_collection_usd=Decimal("10.00"), max_spend_per_company_usd=HARD_SPEND_CEILING_USD,
              max_collection_jobs=30, max_listings_per_brand=10, max_competitors=5, max_videos=5,
              max_reddit_queries=5, max_instagram_posts=20, max_job_attempts=3)
ENV_PREFIX = "APEX_APIFY_"


def limits(overrides: Optional[dict] = None) -> Limits:
    """Defaults, then APEX_APIFY_<FIELD> environment values, then request overrides; each clamped to HARD."""
    base = Limits()
    vals = {}
    for f in base.__dataclass_fields__:
        env = os.environ.get(ENV_PREFIX + f.upper())
        if env is not None:
            vals[f] = env
    vals.update({k: v for k, v in (overrides or {}).items() if k in base.__dataclass_fields__ and v is not None})
    out = {}
    for f, v in vals.items():
        cur, hard = getattr(base, f), getattr(HARD, f)
        typed = Decimal(str(v)) if isinstance(cur, Decimal) else int(v)
        if typed < 0:
            raise ValueError(f"{f} cannot be negative")
        out[f] = min(typed, hard)
    return replace(base, **out)
