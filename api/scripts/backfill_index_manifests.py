"""One-off: backfill index_manifest for untracked KBs from what Qdrant shows.

Run this before changing the desired sparse model (``SPARSE_EMBEDDING_MODEL``).
A KB with no manifest (``index_manifest IS NULL``) is queried with the
*desired* config, so once the desired sparse model changes, an untracked SPLADE
collection would be queried with the new model and the rag-pipeline rejects it.

Each untracked KB whose collection exists is stamped with the manifest it was
actually built with, read per collection from Qdrant (see
``index_manifest.as_built_manifest``):

- dense only -> ``sparse_model=None``;
- sparse vectors without IDF modifier -> ``LEGACY_SPARSE_MODEL`` (SPLADE, the
  only sparse model used before manifest tracking);
- sparse vectors with IDF modifier (BM25) -> reported, never guessed.

The dense model cannot be read from Qdrant and is taken from the desired
config. KBs without a collection are left NULL: their next sync builds one.

KBs that already carry a manifest are not changed, but any disagreement with
Qdrant is reported: the rag-pipeline rejects those KBs until their manifest is
fixed or they are force-reindexed.

``stamp_index_manifests.py`` is the wrong tool here: it stamps the desired
config on every KB, whatever its collection really is.

Usage (from the api/ directory or inside the api container):
    python scripts/backfill_index_manifests.py --qdrant-url http://qdrant:6333 --dry-run
    python scripts/backfill_index_manifests.py --qdrant-url http://qdrant:6333
"""

import argparse
import logging
import sys
import time
from dataclasses import dataclass

import httpx
from sqlmodel import Session, select

from app.core.db import engine
from app.models.tables import KnowledgeBase
from app.services.index_manifest import (
    IndexManifest,
    as_built_manifest,
    desired_manifest,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# The sparse model every hybrid collection was built with before manifest
# tracking (the prod API and rag-pipeline env value).
LEGACY_SPARSE_MODEL = "prithvida/Splade_PP_en_v1"
# Vector names the Haystack Qdrant document store uses for hybrid collections.
DENSE_VECTORS_NAME = "text-dense"
SPARSE_VECTORS_NAME = "text-sparse"
QDRANT_ATTEMPTS = 3


@dataclass(frozen=True)
class QdrantLayout:
    dense_dim: int
    has_sparse: bool
    sparse_idf: bool


def fetch_layout(client: httpx.Client, collection: str) -> QdrantLayout | None:
    """Read a collection's vector layout, or None if it does not exist.

    Transport errors are retried with a warning, then raised.
    """
    for attempt in range(1, QDRANT_ATTEMPTS + 1):
        try:
            response = client.get(f"/collections/{collection}")
            break
        except httpx.TransportError as e:
            if attempt == QDRANT_ATTEMPTS:
                raise
            logger.warning(
                "Qdrant request for %s failed (attempt %d), retrying: %s",
                collection,
                attempt,
                e,
            )
            time.sleep(attempt)
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        raise RuntimeError(
            f"GET /collections/{collection} returned {response.status_code}: "
            f"{response.text}"
        )
    params = response.json()["result"]["config"]["params"]
    vectors = params["vectors"]
    dense = vectors[DENSE_VECTORS_NAME] if DENSE_VECTORS_NAME in vectors else vectors
    sparse = (params.get("sparse_vectors") or {}).get(SPARSE_VECTORS_NAME)
    return QdrantLayout(
        dense_dim=int(dense["size"]),
        has_sparse=sparse is not None,
        sparse_idf=sparse is not None and sparse.get("modifier") == "idf",
    )


def _manifest_or_none(raw: str) -> IndexManifest | None:
    try:
        return IndexManifest.from_json(raw)
    except (ValueError, KeyError, TypeError):
        return None


def backfill(session: Session, client: httpx.Client, dry_run: bool) -> dict[str, int]:
    """Stamp untracked KBs from Qdrant and report tracked ones that disagree.

    Returns counts: ``stamped``, ``no_collection``, ``consistent``,
    ``mismatched`` (tracked, disagrees with Qdrant) and ``unresolved``
    (untracked, cannot be derived from Qdrant).
    """
    desired = desired_manifest()
    counts = dict.fromkeys(
        ("stamped", "no_collection", "consistent", "mismatched", "unresolved"), 0
    )
    for kb in session.exec(select(KnowledgeBase)).all():
        layout = fetch_layout(client, str(kb.id))
        if layout is None:
            counts["no_collection"] += 1
            continue

        stored = _manifest_or_none(kb.index_manifest) if kb.index_manifest else None
        base = stored or desired
        try:
            built = as_built_manifest(
                base,
                dense_dim=layout.dense_dim,
                has_sparse=layout.has_sparse,
                sparse_idf=layout.sparse_idf,
                legacy_sparse_model=LEGACY_SPARSE_MODEL,
            )
        except ValueError as e:
            bucket = "mismatched" if stored else "unresolved"
            counts[bucket] += 1
            logger.error("KB %s (%s): %s", kb.id, bucket, e)
            continue

        if stored is not None:
            if built == stored:
                counts["consistent"] += 1
            else:
                counts["mismatched"] += 1
                logger.error(
                    "KB %s (mismatched): manifest sparse=%s, Qdrant shows sparse=%s",
                    kb.id,
                    stored.sparse_model,
                    built.sparse_model,
                )
            continue

        counts["stamped"] += 1
        logger.info("KB %s: NULL -> as-built sparse=%s", kb.id, built.sparse_model)
        if not dry_run:
            kb.index_manifest = built.to_json()

    if not dry_run and counts["stamped"]:
        session.commit()
    return counts


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--qdrant-url",
        required=True,
        help="Qdrant REST base URL reachable from where the script runs.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be stamped without writing.",
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    with (
        httpx.Client(base_url=args.qdrant_url, timeout=10.0) as client,
        Session(engine) as session,
    ):
        counts = backfill(session, client, args.dry_run)
    logger.info(
        "%s: %s",
        "Dry run" if args.dry_run else "Done",
        " ".join(f"{k}={v}" for k, v in counts.items()),
    )
    if counts["mismatched"] or counts["unresolved"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
