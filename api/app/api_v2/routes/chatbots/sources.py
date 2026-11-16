"""Endpoints linking library data sources into a chatbot's knowledge base.

- ``GET /chatbots/{id}/sources``: current file, Moodle-course and web page links
- ``PUT /chatbots/{id}/sources``: set every file, Moodle-course and web page link
- ``GET /chatbots/{id}/sources/urls``: linked web pages with their ingestion state
- ``GET /chatbots/{id}/sources/urls/{url_id}/pages/{page_id}/parsed-content``:
  text indexed from one fetched page during the last synchronization

The PUT is declarative: the body is the complete desired state of every
source family, so one save starts at most one synchronization. When the
links change, the knowledge base is re-indexed incrementally; when the last
selection is removed, its vector index is dropped instead.
"""

import logging
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from sqlmodel import Session, col, select

from app.api_v2.deps import SessionDep, UserDep
from app.core.broker import broker
from app.models.enums import SourceType
from app.models.schemas import FileParsedContent
from app.models.tables import (
    Chatbot,
    DataSource,
    LibraryUrl,
    LibraryUrlPage,
    UploadedFile,
    User,
)
from app.repositories.chatbot import ChatbotRepository
from app.repositories.job import JobRepository
from app.repositories.knowledge_base import KnowledgeBaseRepository
from app.services.access_service import AccessService
from app.services.chatbot_service import ChatbotService
from app.services.indexing_service import IndexingService
from app.services.knowledgebase_service import KnowledgebaseService
from app.services.library_service import LibraryService
from app.services.rag_service import get_file_parsed_content
from app.services.selection_service import SelectionService
from app.services.url_sources import (
    page_budget,
    url_display_name,
    url_limits,
)

from .router import router
from .schemas import (
    ChatbotMoodleSourceLink,
    ChatbotSourcesResponse,
    ChatbotSourcesUpdate,
    ChatbotSourcesUpdateResponse,
    ChatbotUrlPageInfo,
    ChatbotUrlSourceInfo,
    ChatbotUrlSourcesResponse,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _SourcesSyncState:
    """What a links change did to the index."""

    reindexing: bool
    reindex_error: str | None
    index_cleared: bool


def _get_owned_chatbot(session: SessionDep, chatbot_id: UUID, user: User) -> Chatbot:
    chatbot = ChatbotRepository(session).get(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)
    return chatbot


async def _apply_sources_change(
    session: SessionDep, chatbot: Chatbot, user: User
) -> _SourcesSyncState:
    """Re-index the chatbot's KB, or drop its index when nothing is selected anymore."""
    knowledge_base_id = chatbot.knowledge_base_id
    kb_service = KnowledgebaseService(session)
    indexing_service = IndexingService(broker)

    if kb_service.knowledge_base_has_content(knowledge_base_id):
        ok, error = await indexing_service.trigger_reindex_safe(
            session=session,
            knowledge_base_id=knowledge_base_id,
            user=user,
            force=False,
            force_ocr=chatbot.force_ocr,
        )
        return _SourcesSyncState(
            reindexing=ok, reindex_error=error, index_cleared=False
        )

    active_job = JobRepository(session).get_active_for_knowledge_base(knowledge_base_id)
    if active_job is not None:
        await indexing_service.cancel_job(
            session, active_job.id, "Job cancelled by user"
        )

    cleared = kb_service.clear_knowledgebase_index(knowledge_base_id)
    return _SourcesSyncState(
        reindexing=False, reindex_error=None, index_cleared=cleared
    )


def _read_linked_sources(session: Session, chatbot: Chatbot) -> ChatbotSourcesResponse:
    """The chatbot's saved library links, grouped by source family."""
    file_ids: list[UUID] = []
    url_ids: list[UUID] = []
    moodle_links: list[ChatbotMoodleSourceLink] = []
    kb_links = ChatbotService(session).get_knowledge_base_links(
        chatbot.knowledge_base_id
    )
    for link in kb_links:
        datasource = session.get(DataSource, link.datasource_id)
        if datasource is None:
            continue
        selections = SelectionService.parse_selections(link.selection)
        if datasource.source_type == SourceType.FILE:
            file_ids.extend(SelectionService.extract_file_ids(selections))
        elif datasource.source_type == SourceType.URL:
            url_ids.extend(SelectionService.extract_url_ids(selections))
        elif datasource.source_type == SourceType.MOODLE:
            moodle_links.append(
                ChatbotMoodleSourceLink(
                    datasource_id=datasource.id,
                    course_ids=SelectionService.extract_course_ids(selections),
                )
            )

    return ChatbotSourcesResponse(
        chatbot_id=chatbot.id,
        file_ids=file_ids,
        moodle=moodle_links,
        url_ids=url_ids,
    )


def _owned_file_pool(
    session: Session, user: User, file_ids: list[UUID]
) -> DataSource | None:
    """The user's file pool once every requested id is found in it.

    None when no file is requested. 404 naming the ids missing from the pool.
    """
    if not file_ids:
        return None
    pool = LibraryService(session).get_or_create_file_pool(user)
    owned_ids = set(
        session.exec(
            select(UploadedFile.id)
            .where(col(UploadedFile.id).in_(file_ids))
            .where(UploadedFile.datasource_id == pool.id)
        ).all()
    )
    missing = [str(fid) for fid in file_ids if fid not in owned_ids]
    if missing:
        raise HTTPException(
            status_code=404,
            detail=f"Files not found in your library: {', '.join(missing)}",
        )
    return pool


def _owned_url_pool(
    session: Session, user: User, url_ids: list[UUID]
) -> DataSource | None:
    """The user's web page pool once every requested id is found in it.

    None when no web page is requested. 404 naming the ids missing from the
    pool, 400 when the selection exceeds the chatbot's page budget.
    """
    if not url_ids:
        return None
    pool = LibraryService(session).get_or_create_url_pool(user)
    owned_urls = session.exec(
        select(LibraryUrl)
        .where(col(LibraryUrl.id).in_(url_ids))
        .where(LibraryUrl.datasource_id == pool.id)
    ).all()
    owned_ids = {library_url.id for library_url in owned_urls}
    missing = [str(uid) for uid in url_ids if uid not in owned_ids]
    if missing:
        raise HTTPException(
            status_code=404,
            detail=f"Web pages not found in your library: {', '.join(missing)}",
        )
    pages_requested = sum(page_budget(library_url) for library_url in owned_urls)
    chatbot_pages = url_limits(user).chatbot_pages
    if pages_requested > chatbot_pages:
        raise HTTPException(
            status_code=400,
            detail=(
                f"A chatbot may use at most {chatbot_pages} web pages, "
                f"the selection counts {pages_requested} (a crawl counts its "
                "page limit)"
            ),
        )
    return pool


def _desired_moodle_links(
    links: list[ChatbotMoodleSourceLink],
) -> dict[UUID, list[str]]:
    """Requested courses per Moodle connection. 400 on a repeated connection.

    A connection with an empty course list is left out: it means unlinked.
    """
    desired: dict[UUID, list[str]] = {}
    for link in links:
        if link.datasource_id in desired:
            raise HTTPException(
                status_code=400,
                detail=f"Duplicate Moodle connection in request: {link.datasource_id}",
            )
        if link.course_ids:
            desired[link.datasource_id] = list(dict.fromkeys(link.course_ids))
    return desired


def _same_links(
    current: ChatbotSourcesResponse,
    file_ids: list[UUID],
    url_ids: list[UUID],
    moodle: dict[UUID, list[str]],
) -> bool:
    """Whether the requested links equal the saved ones, ignoring order."""
    current_moodle = {
        link.datasource_id: set(link.course_ids)
        for link in current.moodle
        if link.course_ids
    }
    return (
        set(current.file_ids) == set(file_ids)
        and set(current.url_ids) == set(url_ids)
        and current_moodle
        == {datasource_id: set(courses) for datasource_id, courses in moodle.items()}
    )


def _write_moodle_links(
    session: Session, knowledge_base_id: UUID, moodle: dict[UUID, list[str]]
) -> None:
    """Replace the KB's Moodle links with the desired connections and courses."""
    kb_repo = KnowledgeBaseRepository(session)
    for kb_link in ChatbotService(session).get_knowledge_base_links(knowledge_base_id):
        datasource = session.get(DataSource, kb_link.datasource_id)
        if datasource is None or datasource.source_type != SourceType.MOODLE:
            continue
        if datasource.id not in moodle:
            kb_repo.remove_datasource(
                knowledge_base_id=knowledge_base_id, datasource_id=datasource.id
            )

    for datasource_id, course_ids in moodle.items():
        kb_repo.add_datasource(
            knowledge_base_id=knowledge_base_id,
            datasource_id=datasource_id,
            selection=SelectionService.build_course_selections(course_ids),
        )


def _write_pool_link(
    session: Session,
    knowledge_base_id: UUID,
    requested_pool: DataSource | None,
    existing_pool: DataSource | None,
    selection: list[str],
) -> None:
    """Link the KB to a library pool with the selection, or unlink it when unused."""
    kb_repo = KnowledgeBaseRepository(session)
    if requested_pool is not None:
        kb_repo.add_datasource(
            knowledge_base_id=knowledge_base_id,
            datasource_id=requested_pool.id,
            selection=selection,
        )
    elif existing_pool is not None:
        kb_repo.remove_datasource(
            knowledge_base_id=knowledge_base_id, datasource_id=existing_pool.id
        )


@router.get("/chatbots/{chatbot_id}/sources")
def get_chatbot_sources(
    chatbot_id: UUID,
    session: SessionDep,
    user: UserDep,
) -> ChatbotSourcesResponse:
    """Current library links of the chatbot: files, Moodle courses and web pages."""
    chatbot = _get_owned_chatbot(session, chatbot_id, user)
    return _read_linked_sources(session, chatbot)


@router.put("/chatbots/{chatbot_id}/sources")
async def set_chatbot_sources(
    chatbot_id: UUID,
    body: ChatbotSourcesUpdate,
    session: SessionDep,
    user: UserDep,
) -> ChatbotSourcesUpdateResponse:
    """Set every library link of the chatbot, then synchronize it once.

    Every id is checked before anything is written, so a rejected request
    leaves the links as they were. A request equal to the saved links
    writes nothing and starts no synchronization.
    """
    chatbot = _get_owned_chatbot(session, chatbot_id, user)
    library = LibraryService(session)

    file_ids = list(dict.fromkeys(body.file_ids))
    url_ids = list(dict.fromkeys(body.url_ids))
    moodle = _desired_moodle_links(body.moodle)

    file_pool = _owned_file_pool(session, user, file_ids)
    url_pool = _owned_url_pool(session, user, url_ids)
    for datasource_id in moodle:
        library.get_owned_datasource(user, datasource_id, SourceType.MOODLE)

    moodle_links = [
        ChatbotMoodleSourceLink(datasource_id=datasource_id, course_ids=course_ids)
        for datasource_id, course_ids in moodle.items()
    ]

    current = _read_linked_sources(session, chatbot)
    if _same_links(current, file_ids, url_ids, moodle):
        return ChatbotSourcesUpdateResponse(
            chatbot_id=chatbot.id,
            file_ids=file_ids,
            url_ids=url_ids,
            moodle=moodle_links,
            changed=False,
            reindexing=False,
            reindex_error=None,
            index_cleared=False,
        )

    _write_pool_link(
        session,
        chatbot.knowledge_base_id,
        file_pool,
        library.get_file_pool(user),
        SelectionService.build_file_selections(file_ids),
    )
    _write_pool_link(
        session,
        chatbot.knowledge_base_id,
        url_pool,
        library.get_url_pool(user),
        SelectionService.build_url_selections(url_ids),
    )
    _write_moodle_links(session, chatbot.knowledge_base_id, moodle)

    sync_state = await _apply_sources_change(session, chatbot, user)
    logger.info(
        "Updated chatbot sources",
        extra={
            "chatbot_id": str(chatbot.id),
            "file_count": len(file_ids),
            "url_count": len(url_ids),
            "moodle_connection_count": len(moodle),
            "moodle_course_count": sum(len(c) for c in moodle.values()),
            "reindexing": sync_state.reindexing,
            "index_cleared": sync_state.index_cleared,
        },
    )

    return ChatbotSourcesUpdateResponse(
        chatbot_id=chatbot.id,
        file_ids=file_ids,
        url_ids=url_ids,
        moodle=moodle_links,
        changed=True,
        reindexing=sync_state.reindexing,
        reindex_error=sync_state.reindex_error,
        index_cleared=sync_state.index_cleared,
    )


@router.get("/chatbots/{chatbot_id}/sources/urls")
def get_chatbot_url_sources(
    chatbot_id: UUID,
    session: SessionDep,
    user: UserDep,
) -> ChatbotUrlSourcesResponse:
    """Linked web pages and their fetched pages, with the latest ingestion state.

    The ingestion state comes from the latest job's JobFile row, keyed by
    each page's file_id, so a parse failure shows up here without a
    separate job-status call; a fetch failure is on the entry or page.
    """
    chatbot = _get_owned_chatbot(session, chatbot_id, user)

    pool = LibraryService(session).get_url_pool(user)
    if pool is None:
        return ChatbotUrlSourcesResponse(chatbot_id=chatbot.id, urls=[])

    kb_links = ChatbotService(session).get_knowledge_base_links(
        chatbot.knowledge_base_id
    )
    linked_ids: list[UUID] = []
    for link in kb_links:
        if link.datasource_id != pool.id:
            continue
        selections = SelectionService.parse_selections(link.selection)
        linked_ids.extend(SelectionService.extract_url_ids(selections))

    urls_by_id = {library_url.id: library_url for library_url in pool.library_urls}

    job_repo = JobRepository(session)
    latest_job = job_repo.get_latest_for_knowledge_base(chatbot.knowledge_base_id)
    job_files_by_id = (
        {jf.external_file_id: jf for jf in job_repo.get_job_files(latest_job.id)}
        if latest_job is not None
        else {}
    )

    entries: list[ChatbotUrlSourceInfo] = []
    for url_id in linked_ids:
        library_url = urls_by_id.get(url_id)
        if library_url is None:
            logger.warning(
                "Linked web page missing from the library pool",
                extra={"url_id": str(url_id), "chatbot_id": str(chatbot.id)},
            )
            continue
        pages: list[ChatbotUrlPageInfo] = []
        for page in sorted(library_url.pages, key=lambda p: p.url):
            job_file = job_files_by_id.get(page.file_id)
            pages.append(
                ChatbotUrlPageInfo(
                    id=page.id,
                    url=page.url,
                    title=page.title,
                    failure_reason=page.failure_reason,
                    ingestion_state=job_file.state if job_file else None,
                    ingestion_error=job_file.error_message if job_file else None,
                    ingestion_error_code=job_file.error_code if job_file else None,
                )
            )
        entries.append(
            ChatbotUrlSourceInfo(
                id=library_url.id,
                url=library_url.url,
                display_name=url_display_name(library_url.url),
                title=library_url.title,
                crawl_depth=library_url.crawl_depth,
                fetch_status=library_url.fetch_status,
                failure_reason=library_url.failure_reason,
                last_fetched_at=library_url.last_fetched_at,
                pages=pages,
            )
        )

    return ChatbotUrlSourcesResponse(chatbot_id=chatbot.id, urls=entries)


@router.get(
    "/chatbots/{chatbot_id}/sources/urls/{url_id}/pages/{page_id}/parsed-content"
)
async def get_chatbot_url_parsed_content(
    chatbot_id: UUID,
    url_id: UUID,
    page_id: UUID,
    session: SessionDep,
    user: UserDep,
) -> FileParsedContent:
    """Text indexed from one fetched page, read back from its chunks."""
    chatbot = _get_owned_chatbot(session, chatbot_id, user)
    library_url = LibraryService(session).get_owned_library_url(user, url_id)

    kb_links = ChatbotService(session).get_knowledge_base_links(
        chatbot.knowledge_base_id
    )
    selection_key = SelectionService.build_url_selection(url_id)
    is_linked = any(
        selection_key in SelectionService.parse_selections(link.selection)
        for link in kb_links
    )
    if not is_linked:
        raise HTTPException(
            status_code=404, detail="Web page not linked to this chatbot"
        )

    page = session.get(LibraryUrlPage, page_id)
    if page is None or page.library_url_id != library_url.id:
        raise HTTPException(status_code=404, detail="Page not found")

    return await get_file_parsed_content(
        index_name=str(chatbot.knowledge_base_id),
        file_name=page.title or url_display_name(page.url),
        file_id=page.file_id,
    )
