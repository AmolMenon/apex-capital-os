"""Apify Actor connector: reads the dataset of an existing run (or, historically, ran an APPROVED Actor) and maps
its dataset into the common pipeline. Starting new runs is disabled by the collection policy
(collection_policy.LEGACY_APIFY_LIVE_STARTS); live collection runs only through consumer_intel.discovery. The runner supplies, in ctx.config["_apify"],
the approved Actor entry and the ledger; ctx.secret is the ApifyToken.

Sequence: resume an open run if one exists (never start twice) -> otherwise reserve
budget (local ledger + Apify's reported usage) -> start with hard limits (pinned build,
timeout, memory, maxItems, maxTotalChargeUsd, Apify Proxy off) -> poll with backoff ->
abort if it overruns -> page the dataset from the recorded offset -> map, scope-check
and yield items.
"""
from __future__ import annotations

from typing import Iterator

from consumer_intel import collection_policy as CP
from consumer_intel.apify.client import RUNNING, TERMINAL, ApifyClient, ApifyContractError
from consumer_intel.apify.policy import build_input, map_item, verify_pricing
from consumer_intel.connectors.base import CollectContext, Connector
from consumer_intel.fetcher import AccessFailed, PolicyBlocked
from consumer_intel.pipeline import RawItem

POLL_MIN_S, POLL_MAX_S = 5.0, 60.0


class ApifyActorConnector(Connector):
    source_id = "apify_actor"
    default_base = "https://api.apify.com"
    ceiling = {"posts": "partial", "comments": "partial", "replies": "partial", "history": "partial"}

    def collect(self, ctx: CollectContext) -> Iterator[RawItem]:
        a = ctx.config["_apify"]
        actor, ledger = a["actor"], a["ledger"]
        client = ApifyClient(ctx.fetcher, ctx.secret, base=self.base(ctx))
        row = ledger.open_run()
        if row and row["status"] == "reserved":
            # another worker holds this reservation (or crashed holding it): never start again;
            # the cap stays counted, so a stale reservation fails closed until reviewed
            raise PolicyBlocked("apify_run_in_progress")
        if row and row["status"] == "start_unknown":
            # a previous start may have reached Apify: never start again without operator review
            raise PolicyBlocked("apify_start_outcome_unknown")
        if row is None:
            if ctx.config.get("dataset_id"):
                row = ledger.record_dataset(str(ctx.config["dataset_id"]))
            else:
                if not CP.LEGACY_APIFY_LIVE_STARTS:            # before any request, pricing read or reservation
                    raise PolicyBlocked(CP.LEGACY_APIFY_DISABLED_CODE, CP.LEGACY_APIFY_DISABLED_REASON)
                run_input = build_input(actor, ctx.config.get("input"))
                ledger.precheck()
                verify_pricing(client.actor_pricing(actor["actor_id"]), actor["pricing_model"])
                row = ledger.reserve(client.limits)
                try:
                    info = client.start_run(actor["actor_id"], actor["build"], run_input,
                                            timeout_s=actor["timeout_s"], memory_mb=actor["memory_mb"],
                                            max_items=actor["max_items"],
                                            max_charge_usd=actor["max_charge_usd_per_run"])
                except AccessFailed as exc:
                    if exc.status is not None and 400 <= exc.status < 500:     # definitively refused
                        ledger.update(row["id"], status="start_refused", usage_usd=0.0, charge_cap_usd=0.0,
                                      ingested=True)
                    else:
                        ledger.update(row["id"], status="start_unknown")
                    raise
                except Exception:
                    ledger.update(row["id"], status="start_unknown")
                    raise
                ledger.update(row["id"], info=info)
                row.update(apify_run_id=info.run_id, dataset_id=info.dataset_id, status=info.status)
        if row["mode"] == "run":
            info = self._wait(ctx, client, ledger, row, actor)
            if info.status != "SUCCEEDED":
                ctx.gap(f"apify_run_{info.status.lower().replace('-', '_')}")
            row["dataset_id"] = info.dataset_id or row["dataset_id"]
        if not row["dataset_id"]:
            raise ApifyContractError("run has no dataset")
        yield from self._read(ctx, client, ledger, row, actor)

    def _wait(self, ctx, client, ledger, row, actor):
        info = client.get_run(row["apify_run_id"])
        ledger.update(row["id"], info=info)
        waited, delay = 0.0, POLL_MIN_S
        deadline = actor["timeout_s"] + 300
        while info.status not in TERMINAL:
            if info.status not in RUNNING:
                raise ApifyContractError("unknown run status")
            if waited >= deadline:
                info = client.abort_run(row["apify_run_id"])
                ledger.update(row["id"], info=info)
                ctx.gap("apify_run_aborted_by_apex")
                break
            ctx.fetcher.sleep(delay)
            waited += delay
            delay = min(POLL_MAX_S, delay * 2)
            info = client.get_run(row["apify_run_id"])
            ledger.update(row["id"], info=info)
        return info

    def _read(self, ctx, client, ledger, row, actor):
        offset, cap = row["items_read"], min(int(actor["max_items"]), ctx.max_items)
        while offset < cap:
            page = client.dataset_page(row["dataset_id"], offset, min(1000, cap - offset))
            if not page:
                break
            for rec in page:
                item = map_item(actor, rec)
                if item is None:
                    ctx.gap("apify_out_of_scope_item_dropped")
                    continue
                yield item
            offset += len(page)
            ledger.update(row["id"], items_read=offset)
            ctx.units += len(page)
            if len(page) < min(1000, cap - offset + len(page)):
                break
        if offset >= cap:
            ctx.gap("max_items_reached")
        ledger.update(row["id"], ingested=True)
