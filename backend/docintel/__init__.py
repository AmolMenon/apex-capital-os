"""Document intelligence (Phase 3A): safe multi-format parsing into anchored
segments, versioned storage, and tenant-scoped hybrid retrieval.

Invariants: segment text is exactly what the parser extracted (never generated);
every segment has a format-specific source anchor; nothing here logs document
content (counts, codes and hashes only).
"""
