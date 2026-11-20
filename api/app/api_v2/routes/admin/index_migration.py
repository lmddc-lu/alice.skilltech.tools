"""Admin index status and manual migration onto the desired index config."""

import logging
from collections import Counter
from dataclasses import asdict

from sqlmodel import Session

from app.api_v2.deps import AdminUser, SessionDep
from app.core.broker import broker
from app.models.enums import IndexState
from app.services.index_manifest import IndexManifest, desired_manifest
from app.services.index_migration_service import (
    MAX_KNOWLEDGE_BASES_PER_MIGRATION,
    count_active_ingestion_jobs,
    list_index_status,
    migrate_knowledge_base,
)
from app.services.indexing_service import IndexingService

from .router import router
from .schemas import (
    ChatbotRef,
    IndexMigrationRequest,
    IndexMigrationResponse,
    IndexMigrationResultResponse,
    IndexStatusResponse,
    IndexStatusRowResponse,
    ManifestResponse,
    OwnerRef,
)

logger = logging.getLogger(__name__)


def _manifest_response(manifest: IndexManifest) -> ManifestResponse:
    return ManifestResponse.model_validate(asdict(manifest))


def build_index_status(session: Session) -> IndexStatusResponse:
    rows = list_index_status(session)
    counts = Counter(row.state for row in rows)
    return IndexStatusResponse(
        desired=_manifest_response(desired_manifest()),
        counts={state: counts.get(state, 0) for state in IndexState},
        active_ingestion_jobs=count_active_ingestion_jobs(session),
        max_per_migration=MAX_KNOWLEDGE_BASES_PER_MIGRATION,
        rows=[
            IndexStatusRowResponse(
                knowledge_base_id=row.knowledge_base.id,
                knowledge_base_name=row.knowledge_base.name,
                knowledge_base_status=row.knowledge_base.status,
                last_sync=row.knowledge_base.last_sync,
                last_sync_error=row.knowledge_base.last_sync_error,
                owner=(
                    OwnerRef(
                        id=row.owner.id, email=row.owner.email, name=row.owner.name
                    )
                    if row.owner
                    else None
                ),
                chatbots=[ChatbotRef(id=c.id, name=c.name) for c in row.chatbots],
                state=row.state,
                built=_manifest_response(row.built) if row.built else None,
                active_job_id=row.active_job_id,
                last_chat_at=row.last_chat_at,
            )
            for row in rows
        ],
    )


@router.get("/admin/index/status")
def get_index_status(session: SessionDep, _user: AdminUser) -> IndexStatusResponse:
    """Every KB's index state against the desired config, with the desired config."""
    return build_index_status(session)


@router.post("/admin/index/migrate")
async def migrate_index(
    body: IndexMigrationRequest,
    session: SessionDep,
    user: AdminUser,
) -> IndexMigrationResponse:
    """Start a forced reindex of each KB onto the desired config, as its owner.

    KBs already current or with an active job are skipped; the result says
    why per KB. The request is capped at ``MAX_KNOWLEDGE_BASES_PER_MIGRATION``.
    """
    indexing = IndexingService(broker)
    results = []
    for knowledge_base_id in body.knowledge_base_ids:
        result = await migrate_knowledge_base(session, indexing, knowledge_base_id)
        logger.info(
            "Admin index migration",
            extra={
                "admin_id": str(user.id),
                "knowledge_base_id": str(knowledge_base_id),
                "outcome": result.outcome.value,
                "error": result.error,
            },
        )
        results.append(
            IndexMigrationResultResponse(
                knowledge_base_id=result.knowledge_base_id,
                outcome=result.outcome,
                error=result.error,
            )
        )
    return IndexMigrationResponse(results=results)
