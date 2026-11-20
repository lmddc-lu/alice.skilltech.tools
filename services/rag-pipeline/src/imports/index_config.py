"""Per-collection resolution of the embedding config (dense model, sparse model).

The API dictates the embedding config per request: a collection must be built,
extended and queried with the models it was built with, which only the API's
stored manifest knows. This service's env (``USE_SPARSE_EMBEDDINGS`` /
``SPARSE_EMBED_MODEL``) is only used when a request carries no config at all
(direct curl, standalone use).

Sparse models coexist per collection:

- SPLADE (``prithvida/Splade_PP_en_v1``): learned weights, collection sparse
  vectors without modifier;
- BM25 (``Qdrant/bm25``): term-frequency weights, scored correctly only when
  the collection's sparse vectors carry the IDF modifier.

Qdrant does not store which model built a collection, but it does store
whether it has sparse vectors and their modifier. An existing collection is
checked against the passed config and a mismatch raises, so a collection is
never written or queried with the wrong sparse model. A missing or recreated
collection is built from the passed config.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass

from config import (
    EMBED_MODEL,
    EMBEDDING_DIM,
    QDRANT_TIMEOUT,
    QDRANT_URL,
    SPARSE_EMBED_MODEL,
    USE_SPARSE_EMBEDDINGS,
)
from loguru import logger

BM25_MODEL = "Qdrant/bm25"

_client = None
_client_lock = threading.Lock()


class SparseConfigMismatchError(ValueError):
    """The passed sparse config does not match the existing collection."""


@dataclass(frozen=True)
class Bm25Params:
    """BM25 document-side parameters. They change the stored weights, so a
    collection must keep the values it was built with."""

    disable_stemmer: bool
    avg_len: float


@dataclass(frozen=True)
class SparseSpec:
    """Sparse model identity of a collection."""

    model: str
    bm25: Bm25Params | None

    @property
    def uses_idf(self) -> bool:
        """BM25 needs the collection's IDF modifier; SPLADE must not have it."""
        return self.bm25 is not None

    @property
    def model_kwargs(self) -> dict[str, bool | float] | None:
        """Extra fastembed model arguments for this sparse model."""
        if self.bm25 is None:
            return None
        return {
            "disable_stemmer": self.bm25.disable_stemmer,
            "avg_len": self.bm25.avg_len,
        }


@dataclass(frozen=True)
class EmbeddingConfig:
    """The embedding identity to build or query a collection with."""

    model: str
    dim: int
    distance: str
    sparse: SparseSpec | None


@dataclass(frozen=True)
class CollectionLayout:
    """What Qdrant shows about an existing collection's vectors."""

    has_sparse: bool
    sparse_idf: bool


def _get_client():
    """Lazily build a raw Qdrant client, reusing the document store's own
    connection parameters so it works for every supported QDRANT_URL form.

    Heavy imports are deferred here so this module stays importable (and the
    resolver logic stays unit-testable) without qdrant installed.
    """
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                import qdrant_client
                from haystack_integrations.document_stores.qdrant import (
                    QdrantDocumentStore,
                )

                probe = QdrantDocumentStore(
                    url=QDRANT_URL,
                    index="__resolver_probe__",
                    embedding_dim=EMBEDDING_DIM,
                    recreate_index=False,
                    timeout=QDRANT_TIMEOUT,
                )
                _client = qdrant_client.QdrantClient(**probe._prepare_client_params())
    return _client


def inspect_collection(index_name: str) -> CollectionLayout | None:
    """The layout of an existing collection, or None if it does not exist.

    Qdrant errors propagate: guessing a layout would risk building or querying
    the collection with the wrong vectors.
    """
    from haystack_integrations.document_stores.qdrant.document_store import (
        SPARSE_VECTORS_NAME,
    )

    client = _get_client()
    if not client.collection_exists(index_name):
        return None
    sparse_vectors = client.get_collection(index_name).config.params.sparse_vectors
    if not sparse_vectors or SPARSE_VECTORS_NAME not in sparse_vectors:
        return CollectionLayout(has_sparse=False, sparse_idf=False)
    # qdrant's Modifier is a str enum, so it compares equal to its value
    modifier = sparse_vectors[SPARSE_VECTORS_NAME].modifier
    return CollectionLayout(has_sparse=True, sparse_idf=modifier == "idf")


def check_layout_matches(
    index_name: str, layout: CollectionLayout, sparse: SparseSpec | None
) -> None:
    """Raise if an existing collection was not built with ``sparse``."""
    if layout.has_sparse and sparse is None:
        raise SparseConfigMismatchError(
            f"Collection '{index_name}' has sparse vectors but the embedding "
            "config has no sparse model. Its index manifest does not match "
            "Qdrant: fix the manifest or force a reindex."
        )
    if not layout.has_sparse and sparse is not None:
        raise SparseConfigMismatchError(
            f"Collection '{index_name}' is dense only but the embedding config "
            f"has sparse model '{sparse.model}'. Its index manifest does not "
            "match Qdrant: fix the manifest or force a reindex."
        )
    if sparse is not None and layout.sparse_idf != sparse.uses_idf:
        raise SparseConfigMismatchError(
            f"Collection '{index_name}' has sparse IDF modifier "
            f"{layout.sparse_idf} but sparse model '{sparse.model}' needs "
            f"{sparse.uses_idf}. It was built with another sparse model: fix "
            "the manifest or force a reindex."
        )


def resolve_sparse_for_index(
    index_name: str, recreate: bool, sparse: SparseSpec | None
) -> bool:
    """Whether to build/query ``index_name`` with sparse embeddings.

    A recreated or missing collection is built from ``sparse``. An existing
    collection must match ``sparse`` (see ``check_layout_matches``).
    """
    if recreate:
        return sparse is not None
    layout = inspect_collection(index_name)
    if layout is None:
        return sparse is not None
    check_layout_matches(index_name, layout, sparse)
    return layout.has_sparse


def env_default_layout() -> CollectionLayout:
    """The layout a collection gets when created without an API config."""
    return CollectionLayout(
        has_sparse=USE_SPARSE_EMBEDDINGS,
        sparse_idf=USE_SPARSE_EMBEDDINGS and SPARSE_EMBED_MODEL == BM25_MODEL,
    )


def layout_for_management(index_name: str) -> CollectionLayout:
    """The layout document-management operations open ``index_name`` with.

    List/stats/delete carry no embedding config and never embed, so they only
    need to match the existing collection. The document store creates a
    missing collection on first use; it then gets the env default layout, and
    the KB's first sync (always forced) recreates it from the API config.
    """
    return inspect_collection(index_name) or env_default_layout()


def parse_sparse_spec(model: str | None, bm25: object) -> SparseSpec | None:
    """Validate a sparse model identity and its parameters.

    ``Qdrant/bm25`` requires ``bm25`` as ``{"disable_stemmer": bool,
    "avg_len": number}``; other sparse models take no parameters.
    """
    if model is None:
        if bm25 is not None:
            raise ValueError(f"sparse_bm25 {bm25!r} given without a sparse_model")
        return None
    if model != BM25_MODEL:
        if bm25 is not None:
            raise ValueError(f"sparse_bm25 {bm25!r} given for sparse model {model!r}")
        return SparseSpec(model=model, bm25=None)
    if not isinstance(bm25, dict):
        raise ValueError(
            f"Sparse model {BM25_MODEL!r} requires sparse_bm25 "
            f'{{"disable_stemmer": bool, "avg_len": number}}, got {bm25!r}'
        )
    disable_stemmer = bm25.get("disable_stemmer")
    avg_len = bm25.get("avg_len")
    if not isinstance(disable_stemmer, bool):
        raise ValueError(
            f"sparse_bm25.disable_stemmer must be a bool, got {disable_stemmer!r}"
        )
    if isinstance(avg_len, bool) or not isinstance(avg_len, int | float):
        raise ValueError(f"sparse_bm25.avg_len must be a number, got {avg_len!r}")
    if avg_len <= 0:
        raise ValueError(f"sparse_bm25.avg_len must be positive, got {avg_len!r}")
    return SparseSpec(
        model=model,
        bm25=Bm25Params(disable_stemmer=disable_stemmer, avg_len=float(avg_len)),
    )


def parse_embedding_config(value) -> dict | None:
    """Normalise a passed embedding config (dict or JSON string) to a dict.

    Returns None when nothing usable was passed, so callers fall back to env.
    """
    if not value:
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError) as e:
            logger.warning(f"Ignoring unparseable embedding_config: {e}")
            return None
    return value if isinstance(value, dict) else None


def resolve_embedding_config(passed) -> EmbeddingConfig:
    """Resolve the embedding config to build/query with.

    The API dictates the config per request (single source of truth). When a
    field is absent, or nothing is passed at all (direct curl, older caller),
    fall back to this service's env, so the pipeline stays usable standalone.
    An explicit ``sparse_model`` key (even null, meaning dense) always wins
    over the env. The env fallback does not support BM25, since its
    parameters must come from the API's manifest.
    """
    cfg = parse_embedding_config(passed) or {}
    if "sparse_model" in cfg:
        sparse = parse_sparse_spec(cfg["sparse_model"], cfg.get("sparse_bm25"))
    else:
        env_model = SPARSE_EMBED_MODEL if USE_SPARSE_EMBEDDINGS else None
        sparse = parse_sparse_spec(env_model, None)
    return EmbeddingConfig(
        model=cfg.get("model") or EMBED_MODEL,
        dim=int(cfg.get("dim") or EMBEDDING_DIM),
        distance=cfg.get("distance") or "cosine",
        sparse=sparse,
    )
