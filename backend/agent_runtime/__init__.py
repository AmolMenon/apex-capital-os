"""Durable, tenant-scoped agent runtime (Phase 2).

Agents declare typed input/output schemas and the tools they may use; the runtime
persists jobs, runs them with leases (crash recovery), retries, cancellation and
idempotent enqueueing, and records an append-only event trail and LLM ledger.
"""
