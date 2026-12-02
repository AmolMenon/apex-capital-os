"""Segment embedding providers (configurable, local by default).

Contract (`EmbeddingProvider`): a stable `name` (stored on every version as
doc_versions.embedding_model), a fixed `dim`, unit-length float vectors from
`embed_many(texts)`, and `transmits_content`: whether document text leaves this
service. Only providers with ``transmits_content = False`` can be registered or
selected (Phase 3B: no external document transmission). Adding a learned local
model later is a registration, not a schema change; switching models takes
effect for new and reprocessed versions, and retrieval only compares vectors of
the same model.

`local-hash-v1` (default): deterministic signed feature hashing of word unigrams
and bigrams into 384 dimensions, L2-normalised. It captures lexical overlap
including word order; it is NOT a learned semantic model, and retrieval reports
the model name so this is never mistaken for one.
"""
from __future__ import annotations

import hashlib
import math
import re
from typing import Callable, ClassVar, Protocol, Sequence, runtime_checkable

TOKEN = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)?")
DIM = 384
_NAME = re.compile(r"^[a-z0-9][a-z0-9.\-]{1,78}$")


class EmbeddingConfigError(ValueError):
    pass


@runtime_checkable
class EmbeddingProvider(Protocol):
    name: str
    dim: int
    transmits_content: bool

    def embed_many(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed(self, text: str) -> list[float]: ...


class LocalHashEmbedder:
    name: ClassVar[str] = "local-hash-v1"
    dim: ClassVar[int] = DIM
    transmits_content: ClassVar[bool] = False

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

    def embed_many(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed(t) for t in texts]


_PROVIDERS: dict[str, Callable[[], EmbeddingProvider]] = {}


def register_provider(name: str, factory: Callable[[], EmbeddingProvider], *, transmits_content: bool) -> None:
    """Register a provider factory. Providers that send document text anywhere are refused."""
    if not _NAME.match(name or ""):
        raise EmbeddingConfigError("invalid embedding provider name")
    if transmits_content:
        raise EmbeddingConfigError(
            f"embedding provider {name!r} transmits document content outside the service; not permitted")
    if name in _PROVIDERS:
        raise EmbeddingConfigError(f"embedding provider {name!r} already registered")
    _PROVIDERS[name] = factory


def available_providers() -> list[str]:
    return sorted(_PROVIDERS)


def get_embedder(name: str | None = None) -> EmbeddingProvider:
    from core.config import settings

    name = name or settings.EMBEDDING_MODEL
    if name not in _PROVIDERS:
        raise EmbeddingConfigError(f"unsupported EMBEDDING_MODEL {name!r}; available: {available_providers()}")
    provider = _PROVIDERS[name]()
    if provider.name != name or provider.transmits_content or not isinstance(provider, EmbeddingProvider):
        raise EmbeddingConfigError(f"embedding provider {name!r} violates the provider contract")
    return provider


register_provider(LocalHashEmbedder.name, LocalHashEmbedder, transmits_content=False)
