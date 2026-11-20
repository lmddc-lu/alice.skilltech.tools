"""Index (vector collection) build manifest and drift detection.

Records the embedding/index configuration a Qdrant collection was built with so
config drift can be detected *before* a stale collection is queried. The three
drift types fail very differently:

- sparse on/off and embedding **dim** change are visible in Qdrant and make the
  document store raise loudly on init;
- an embedding **model** swap at the *same* dimension is invisible to Qdrant
  (it does not store the model identity) and returns silently-wrong results.

This manifest is the out-of-band source of truth that closes the silent-failure
gap. A dense identity change (model, dim, distance, schema version) makes the
desired manifest's fingerprint stop matching the collection's, so the collection
is flagged stale and rebuilt on its next sync.

The sparse model is recorded but rolled out progressively instead: a collection
keeps being served with the sparse model it was built with (SPLADE, BM25 or
none) until a forced reindex rebuilds it with the desired one. New KBs get the
desired sparse model on their first build.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict, dataclass, replace
from typing import TypedDict

from fastapi import HTTPException

from app.core.config import settings
from app.models.enums import IndexState
from app.models.tables import KnowledgeBase

logger = logging.getLogger(__name__)

# Fields that, if changed, invalidate existing vectors and require a rebuild
# before the collection can be queried correctly. The sparse fields are not in
# it: a collection is served with its own recorded sparse model, so a sparse
# change only applies on a forced reindex. Chunker fields are recorded in the
# manifest for debugging but are quality-only (they do not break queries);
# bump INDEX_SCHEMA_VERSION to force a rebuild when only chunking changes.
_FINGERPRINT_FIELDS = (
    "schema_version",
    "embedding_model",
    "embedding_dim",
    "distance",
)

BM25_MODEL = "Qdrant/bm25"


@dataclass(frozen=True)
class Bm25Params:
    """BM25 document-side parameters a collection was built with.

    They change the stored sparse weights, so they are part of the collection's
    sparse identity. The rag-pipeline passes them to fastembed.
    """

    disable_stemmer: bool
    avg_len: float


class Bm25WireParams(TypedDict):
    """BM25 parameters as pushed to the rag-pipeline."""

    disable_stemmer: bool
    avg_len: float


class EmbeddingWireConfig(TypedDict):
    """The embedding identity pushed to the rag-pipeline."""

    model: str
    dim: int
    distance: str
    sparse_model: str | None
    sparse_bm25: Bm25WireParams | None


@dataclass(frozen=True)
class IndexManifest:
    """How a Qdrant collection was built."""

    schema_version: int
    embedding_model: str
    embedding_dim: int
    distance: str
    sparse_model: str | None
    sparse_bm25: Bm25Params | None
    chunker_tokenizer: str
    chunker_max_tokens: int

    def __post_init__(self) -> None:
        # BM25 parameters are required for BM25 and forbidden otherwise
        if (self.sparse_model == BM25_MODEL) != (self.sparse_bm25 is not None):
            raise ValueError(
                f"sparse_bm25 {self.sparse_bm25!r} does not match sparse model "
                f"{self.sparse_model!r}: it is required for {BM25_MODEL!r} "
                "and forbidden otherwise"
            )

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    def to_wire(self) -> EmbeddingWireConfig:
        """The embedding identity to push to the rag-pipeline (no secrets/endpoint).

        The pipeline builds/queries with exactly these fields, so they must
        describe the collection this manifest belongs to.
        """
        return {
            "model": self.embedding_model,
            "dim": self.embedding_dim,
            "distance": self.distance,
            "sparse_model": self.sparse_model,
            "sparse_bm25": (
                Bm25WireParams(
                    disable_stemmer=self.sparse_bm25.disable_stemmer,
                    avg_len=self.sparse_bm25.avg_len,
                )
                if self.sparse_bm25
                else None
            ),
        }

    @classmethod
    def from_json(cls, raw: str) -> IndexManifest:
        data = json.loads(raw)
        return cls(
            schema_version=int(data["schema_version"]),
            embedding_model=str(data["embedding_model"]),
            embedding_dim=int(data["embedding_dim"]),
            distance=str(data["distance"]),
            sparse_model=data.get("sparse_model"),
            sparse_bm25=_parse_bm25(data.get("sparse_bm25")),
            chunker_tokenizer=str(data.get("chunker_tokenizer", "")),
            chunker_max_tokens=int(data.get("chunker_max_tokens", 0)),
        )

    @property
    def fingerprint(self) -> str:
        """Stable hash of the query-affecting subset.

        Two collections with the same fingerprint can serve each other's
        queries; a different fingerprint means a rebuild is required.
        """
        subset = {field: getattr(self, field) for field in _FINGERPRINT_FIELDS}
        blob = json.dumps(subset, sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _parse_bm25(raw: object) -> Bm25Params | None:
    """Parse stored BM25 parameters; absent in manifests without BM25."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise TypeError(f"sparse_bm25 must be an object, got {raw!r}")
    return Bm25Params(
        disable_stemmer=bool(raw["disable_stemmer"]),
        avg_len=float(raw["avg_len"]),
    )


def desired_manifest() -> IndexManifest:
    """The manifest the system currently wants every collection built with.

    BM25 is used without stemmer: content is mostly French, German and
    Luxembourgish (no Snowball stemmer), and exact codes and acronyms must
    match as written. Stopwords are down-weighted by the collection's IDF.
    """
    sparse_model = settings.SPARSE_EMBEDDING_MODEL or None
    sparse_bm25 = (
        Bm25Params(disable_stemmer=True, avg_len=settings.SPARSE_BM25_AVG_LEN)
        if sparse_model == BM25_MODEL
        else None
    )
    return IndexManifest(
        schema_version=settings.INDEX_SCHEMA_VERSION,
        embedding_model=settings.EMBEDDING_MODEL,
        embedding_dim=settings.EMBEDDING_DIM,
        distance=settings.EMBEDDING_DISTANCE,
        sparse_model=sparse_model,
        sparse_bm25=sparse_bm25,
        chunker_tokenizer=settings.CHUNKER_TOKENIZER,
        chunker_max_tokens=settings.CHUNKER_MAX_TOKENS,
    )


def wire_embedding_config() -> EmbeddingWireConfig:
    """The *desired* embedding config: what a (re)built collection should use.

    This is the push half of the single-source-of-truth design: the API
    dictates the embedding identity (not secrets/endpoint, those stay in the
    pipeline's env) so the pipeline builds with exactly what ``desired_manifest``
    records. Use it for a forced reindex; for queries and incremental adds use
    ``wire_config_for_manifest`` so an existing collection keeps being served
    with the model it was actually built with (progressive migration).
    """
    return desired_manifest().to_wire()


def _parse_manifest_or_none(stored_manifest_json: str | None) -> IndexManifest | None:
    """Parse a stored manifest, or return None if it is absent or unparseable.

    Centralises the "a missing or bad manifest must never wedge chat" guard:
    callers fall back to the desired config / treat the KB as non-stale. NULL is
    expected (brand-new or pre-tracking KB) and silent; an unparseable row is
    logged so a corrupt manifest is visible without breaking queries.
    """
    if not stored_manifest_json:
        return None
    try:
        return IndexManifest.from_json(stored_manifest_json)
    except (ValueError, KeyError, TypeError) as e:
        logger.warning("Unparseable index_manifest, falling back to desired: %s", e)
        return None


def wire_config_for_manifest(
    stored_manifest_json: str | None,
) -> EmbeddingWireConfig:
    """The embedding config to query/incrementally-ingest an existing collection.

    A collection must be served with the embedding model it was built with, not
    the current desired one otherwise a model swap returns silently-wrong
    results until the collection is reindexed. The stored manifest is that
    record (Qdrant cannot report the model itself). This lets old and new models
    coexist: each KB stays on its own model until a forced reindex migrates it.

    Falls back to the desired config when no manifest is recorded yet (NULL: a
    brand-new KB, or one built before manifest tracking) or it is unparseable,
    so behaviour matches the pre-progressive default in those cases.
    """
    stored = _parse_manifest_or_none(stored_manifest_json)
    return stored.to_wire() if stored else wire_embedding_config()


@dataclass(frozen=True)
class DriftResult:
    stale: bool
    reason: str | None = None


def evaluate_drift(stored_manifest_json: str | None) -> DriftResult:
    """Compare a collection's stored manifest against the desired config.

    A missing manifest (NULL) is treated as NOT stale: existing collections are
    backfilled to the current manifest by migration, and a brand-new KB has no
    collection to be stale against yet. Only an explicitly-recorded, differing
    fingerprint counts as drift. An unparseable manifest is likewise treated as
    non-stale so a bad row can never wedge chat.
    """
    desired = desired_manifest()
    stored = _parse_manifest_or_none(stored_manifest_json)
    if stored is None or stored.fingerprint == desired.fingerprint:
        return DriftResult(stale=False)

    reason = (
        f"built with {stored.embedding_model}/dim={stored.embedding_dim}/"
        f"{stored.distance} (v{stored.schema_version}); "
        f"desired {desired.embedding_model}/dim={desired.embedding_dim}/"
        f"{desired.distance} (v{desired.schema_version})"
    )
    return DriftResult(stale=True, reason=reason)


def rebuild_decision(stored_manifest_json: str | None) -> DriftResult:
    """Whether the next sync must recreate the collection (forced rebuild).

    Unlike ``evaluate_drift`` (which errs towards serving), this errs towards
    rebuilding: a NULL or unparseable manifest forces a rebuild, because only
    a forced build guarantees the collection matches the desired config before
    the completion handler stamps it. A recorded manifest forces a rebuild
    exactly when its fingerprint drifted; otherwise the sync can stay
    incremental.
    """
    stored = _parse_manifest_or_none(stored_manifest_json)
    if stored is None:
        return DriftResult(stale=True, reason="no index manifest recorded")
    return evaluate_drift(stored_manifest_json)


def sparse_migration_pending(stored_manifest_json: str | None) -> bool:
    """Whether a KB is hybrid with a sparse identity other than the desired one.

    Such KBs keep being served with their own sparse model and move to the
    desired one on a forced reindex. Dense-only and unrecorded KBs are not
    included: they change only when someone forces their reindex.
    """
    stored = _parse_manifest_or_none(stored_manifest_json)
    if stored is None or stored.sparse_model is None:
        return False
    desired = desired_manifest()
    return (stored.sparse_model, stored.sparse_bm25) != (
        desired.sparse_model,
        desired.sparse_bm25,
    )


def upgrade_available(stored_manifest_json: str | None) -> bool:
    """Whether a forced reindex would build the collection differently.

    Broader than ``evaluate_drift``: it also counts the sparse model, the BM25
    parameters and the chunker, which a collection keeps until a forced
    reindex. The owner's explicit update forces that rebuild; other syncs stay
    incremental and the batch reindex scripts migrate the rest. An unrecorded
    or unparseable manifest is not counted, as in ``evaluate_drift``.
    """
    stored = _parse_manifest_or_none(stored_manifest_json)
    return stored is not None and stored != desired_manifest()


def index_state(stored_manifest_json: str | None) -> IndexState:
    """Classify a collection against the desired config (see ``IndexState``).

    Stale wins over outdated: a stale collection is also outdated, but it
    already returns wrong results.
    """
    if _parse_manifest_or_none(stored_manifest_json) is None:
        return IndexState.UNKNOWN
    if evaluate_drift(stored_manifest_json).stale:
        return IndexState.STALE
    if upgrade_available(stored_manifest_json):
        return IndexState.OUTDATED
    return IndexState.CURRENT


def stored_manifest(stored_manifest_json: str | None) -> IndexManifest | None:
    """A KB's recorded manifest, or None when absent or unparseable."""
    return _parse_manifest_or_none(stored_manifest_json)


def as_built_manifest(
    base: IndexManifest,
    dense_dim: int,
    has_sparse: bool,
    sparse_idf: bool,
    legacy_sparse_model: str,
) -> IndexManifest:
    """The manifest of an existing collection, from what Qdrant shows.

    ``base`` supplies what Qdrant cannot show (dense model, chunker, BM25
    parameters). A sparse collection without the IDF modifier was built with a
    learned sparse model: it keeps ``base``'s one if it has one, else it is
    recorded as ``legacy_sparse_model``. Raises ``ValueError`` when Qdrant
    contradicts ``base`` in a way that cannot be resolved from Qdrant alone.
    """
    if dense_dim != base.embedding_dim:
        raise ValueError(
            f"collection dense dim {dense_dim} != manifest dim {base.embedding_dim}"
        )
    if not has_sparse:
        return replace(base, sparse_model=None, sparse_bm25=None)
    if sparse_idf:
        if base.sparse_bm25 is None:
            raise ValueError(
                "collection has the sparse IDF modifier (BM25) but the manifest "
                f"sparse model is {base.sparse_model!r}"
            )
        return base
    sparse_model = (
        base.sparse_model
        if base.sparse_model not in (None, BM25_MODEL)
        else legacy_sparse_model
    )
    return replace(base, sparse_model=sparse_model, sparse_bm25=None)


def enforce_index_freshness(kb: KnowledgeBase) -> None:
    """Apply the configured drift policy to a KB about to be queried.

    Policy is ``settings.INDEX_DRIFT_ENFORCEMENT``:

    - ``off``: do nothing;
    - ``warn``: log a warning if stale, still serve (default; dormant while the
      desired config equals what collections were built with);
    - ``block``: reject a stale KB with 409 so a drifted collection is never
      queried (turn this on once the backfill/reindex story is wired).

    Raises ``HTTPException(409)`` only under ``block``.
    """
    policy = settings.INDEX_DRIFT_ENFORCEMENT
    if policy == "off":
        return

    drift = evaluate_drift(kb.index_manifest)
    if not drift.stale:
        return

    logger.warning("Index drift for KB %s: %s", kb.id, drift.reason)
    if policy == "block":
        raise HTTPException(
            status_code=409,
            detail=(
                "This chatbot's knowledge base needs reindexing after a "
                "configuration change. Please reindex before chatting."
            ),
        )
