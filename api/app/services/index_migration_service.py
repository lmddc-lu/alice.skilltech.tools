"""Migration of knowledge bases onto the desired index config.

A KB keeps being served with the config its collection was built with (see
``index_manifest``). Migrating it means a forced reindex as its owner, which
rebuilds the collection in place and restamps its manifest on completion.
The chatbot answers from a partial index until that job finishes.

Used by the admin panel and the batch reindex scripts.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlmodel import Session, col, select

from app.models.enums import IndexMigrationOutcome, IndexState, JobStatus, JobType
from app.models.tables import Chatbot, Job, KnowledgeBase, User
from app.services.index_manifest import IndexManifest, index_state, stored_manifest
from app.services.indexing_service import IndexingService

# A forced reindex is a full re-embed and the ingestion queue is first in,
# first out, so a large batch would sit in front of users' own uploads.
MAX_KNOWLEDGE_BASES_PER_MIGRATION = 10

_ACTIVE_JOB_STATUSES = (JobStatus.PENDING.value, JobStatus.RUNNING.value)


@dataclass(frozen=True)
class IndexStatusRow:
    """One KB as the admin index page shows it."""

    knowledge_base: KnowledgeBase
    owner: User | None
    chatbots: list[Chatbot]
    state: IndexState
    built: IndexManifest | None
    active_job_id: UUID | None
    last_chat_at: datetime | None


@dataclass(frozen=True)
class MigrationResult:
    knowledge_base_id: UUID
    outcome: IndexMigrationOutcome
    error: str | None


def list_index_status(session: Session) -> list[IndexStatusRow]:
    """Every KB with its index state, owner, chatbots and active job."""
    knowledge_bases = session.exec(select(KnowledgeBase)).all()
    owners = {user.id: user for user in session.exec(select(User)).all()}

    chatbots_by_kb: dict[UUID, list[Chatbot]] = {}
    for chatbot in session.exec(select(Chatbot)).all():
        chatbots_by_kb.setdefault(chatbot.knowledge_base_id, []).append(chatbot)

    active_job_by_kb: dict[UUID, UUID] = {}
    for job in session.exec(
        select(Job).where(
            col(Job.knowledge_base_id).is_not(None),
            col(Job.status).in_(_ACTIVE_JOB_STATUSES),
        )
    ).all():
        if job.knowledge_base_id is not None:
            active_job_by_kb[job.knowledge_base_id] = job.id

    rows = []
    for kb in knowledge_bases:
        chatbots = chatbots_by_kb.get(kb.id, [])
        chat_times = [
            c.last_chat_request_at for c in chatbots if c.last_chat_request_at
        ]
        rows.append(
            IndexStatusRow(
                knowledge_base=kb,
                owner=owners.get(kb.user_id),
                chatbots=chatbots,
                state=index_state(kb.index_manifest),
                built=stored_manifest(kb.index_manifest),
                active_job_id=active_job_by_kb.get(kb.id),
                last_chat_at=max(chat_times) if chat_times else None,
            )
        )
    return rows


def count_active_ingestion_jobs(session: Session) -> int:
    """Pending or running ingestion jobs, all users included."""
    return len(
        session.exec(
            select(Job.id).where(
                Job.job_type == JobType.INGESTION.value,
                col(Job.status).in_(_ACTIVE_JOB_STATUSES),
            )
        ).all()
    )


async def migrate_knowledge_base(
    session: Session,
    indexing: IndexingService,
    knowledge_base_id: UUID,
) -> MigrationResult:
    """Start a forced reindex of one KB as its owner, unless it must be skipped.

    Skips a KB already on the desired config, and one with an active job:
    a reindex trigger cancels the KB's running job, which may be the owner's.
    """
    kb = session.get(KnowledgeBase, knowledge_base_id)
    if kb is None:
        return MigrationResult(knowledge_base_id, IndexMigrationOutcome.NOT_FOUND, None)
    if index_state(kb.index_manifest) == IndexState.CURRENT:
        return MigrationResult(
            knowledge_base_id, IndexMigrationOutcome.ALREADY_CURRENT, None
        )
    active_job = session.exec(
        select(Job.id).where(
            Job.knowledge_base_id == kb.id,
            col(Job.status).in_(_ACTIVE_JOB_STATUSES),
        )
    ).first()
    if active_job is not None:
        return MigrationResult(
            knowledge_base_id, IndexMigrationOutcome.JOB_ACTIVE, None
        )
    owner = session.get(User, kb.user_id)
    if owner is None:
        return MigrationResult(
            knowledge_base_id, IndexMigrationOutcome.OWNER_NOT_FOUND, None
        )

    force_ocr = any(chatbot.force_ocr for chatbot in kb.chatbots)
    ok, error = await indexing.trigger_reindex_safe(
        session, kb.id, owner, force=True, force_ocr=force_ocr
    )
    if not ok:
        return MigrationResult(knowledge_base_id, IndexMigrationOutcome.FAILED, error)
    return MigrationResult(knowledge_base_id, IndexMigrationOutcome.STARTED, None)
