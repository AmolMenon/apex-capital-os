"""Segment embeddings.

`local-hash-v1`: deterministic signed feature hashing of word unigrams and
bigrams into 384 dimensions, L2-normalised. Runs locally (no data leaves the
service, no network in CI). It captures lexical overlap including word order;
it is NOT a learned semantic model, and retrieval reports the model name so this
is never mistaken for one. A learned embedding provider can be added behind the
same interface (EMBEDDING_MODEL) without schema changes.
"""
from __future__ import annotations

import hashlib
import math
import re

TOKEN = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)?")
DIM = 384


class LocalHashEmbedder:
    name = "local-hash-v1"
    dim = DIM

    def embed(self, text: str) -> list[float]:
        tokens = TOKEN.findall((text or "").lower())
        features = tokens + [f"{a} {b}" for a, b in zip(tokens, tokens[1:])]
        counts: dict[str, int] = {}
        for f in features:
            counts[f] = counts.get(f, 0) + 1
        vec = [0.0] * self.dim
        for feature, n in counts.items():
            h = hashlib.blake2b(feature.encode(), digest_size=8).digest()
            idx = int.from_bytes(h[:4], "little") % self.dim
            sign = 1.0 if h[4] & 1 else -1.0
            vec[idx] += sign * (1.0 + math.log(n))
        norm = math.sqrt(sum(v * v for v in vec))
        return [v / norm for v in vec] if norm else vec


def get_embedder(name: str | None = None):
    from core.config import settings

    name = name or settings.EMBEDDING_MODEL
    if name == LocalHashEmbedder.name:
        return LocalHashEmbedder()
    raise ValueError(f"unsupported EMBEDDING_MODEL {name!r}")
