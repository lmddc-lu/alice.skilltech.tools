"""Library web page endpoints: the user's personal pool of URLs.

- ``GET    /library/urls``: list the user's web pages, their fetched pages and
  the chatbots linking them
- ``POST   /library/urls``: add web pages (one per pasted line) and fetch them
- ``POST   /library/urls/{url_id}/refetch``: fetch a web page again now and
  sync the chatbots using it
- ``PATCH  /library/urls/{url_id}``: change a web page's crawl depth and page
  cap, then fetch it again and sync the chatbots using it
- ``GET    /library/urls/{url_id}/pages/{page_id}/content``: extracted
  markdown of one fetched page, as the chatbot reads it
- ``DELETE /library/urls/{url_id}``: delete a web page (blocked while linked)

Adding a web page queues a fetch right away, so the title, a preview and
any failure reason show up before the page is linked to a chatbot. The
list reports the fetch state; the frontend polls it while an entry is
``fetching``.
"""

import logging
from typing import Any
from uuid import UUID

from fastapi import HTTPException, Request
from sqlmodel import Session

from app.api_v2.deps import SessionDep, UserDep
from app.api_v2.file_streaming import read_stored_text
from app.core.broker import broker
from app.core.config import settings
from app.core.rate_limit import limiter
from app.core.storage import StorageManager, get_library_url_path
from app.models.enums import SourceType, UrlRejectionReason
from app.models.tables import Chatbot, DataSource, LibraryUrl, User
from app.services.library_service import LibraryService
from app.services.url_sources import (
    URL_CHATBOT_BUDGET_EXCEEDED,
    URL_LIBRARY_BUDGET_EXCEEDED,
    LibraryUrlRejectedError,
    crawl_page_budget,
    ensure_url_sources_enabled,
    normalize_library_url,
    page_budget,
    publish_url_fetch,
    url_display_name,
    url_limits,
    validate_crawl_settings,
    validate_library_url,
)

from .linked_sync import sync_linked_chatbots
from .router import router
from .schemas import (
    LibraryUrlInfo,
    LibraryUrlPageContent,
    LibraryUrlPageInfo,
    LibraryUrlsCreate,
    LibraryUrlsCreateResponse,
    LibraryUrlsResponse,
    LibraryUrlUpdate,
    LinkedChatbotInfo,
    LinkedChatbotsSync,
    RejectedLibraryUrl,
)

logger = logging.getLogger(__name__)


def _build_url_info(
    library_url: LibraryUrl, linked_chatbots: list[Chatbot]
) -> LibraryUrlInfo:
    return LibraryUrlInfo(
        id=library_url.id,
        url=library_url.url,
        display_name=url_display_name(library_url.url),
        added_at=library_url.added_at,
        linked_chatbots=[
            LinkedChatbotInfo(id=chatbot.id, name=chatbot.name)
            for chatbot in linked_chatbots
        ],
        crawl_depth=library_url.crawl_depth,
        max_pages=library_url.max_pages,
        fetch_status=library_url.fetch_status,
        failure_reason=library_url.failure_reason,
        failure_detail=library_url.failure_detail,
        title=library_url.title,
        last_fetched_at=library_url.last_fetched_at,
        last_changed_at=library_url.last_changed_at,
        pages=[
            LibraryUrlPageInfo(
                id=page.id,
                url=page.url,
                title=page.title,
                failure_reason=page.failure_reason,
                failure_detail=page.failure_detail,
                content_type=page.content_type,
                char_count=page.char_count,
                excerpt=page.excerpt,
                last_fetched_at=page.last_fetched_at,
                last_changed_at=page.last_changed_at,
            )
            for page in sorted(library_url.pages, key=lambda p: p.url)
        ],
    )


@router.get("/library/urls")
def list_library_urls(
    session: SessionDep,
    user: UserDep,
) -> LibraryUrlsResponse:
    """List the user's web pages with their pages and the chatbots linking them."""
    library = LibraryService(session)
    pool = library.get_url_pool(user)
    if pool is None:
        return LibraryUrlsResponse(
            urls=[],
            total_urls=0,
            pages_used=0,
            limits=url_limits(user),
            enabled=settings.URL_SOURCES_ENABLED,
        )

    urls = sorted(pool.library_urls, key=lambda u: u.added_at, reverse=True)
    linked_by_url = library.get_linked_chatbots_by_url(pool.id)

    url_infos = [
        _build_url_info(library_url, linked_by_url.get(library_url.id, []))
        for library_url in urls
    ]
    return LibraryUrlsResponse(
        urls=url_infos,
        total_urls=len(url_infos),
        pages_used=sum(page_budget(library_url) for library_url in urls),
        limits=url_limits(user),
        enabled=settings.URL_SOURCES_ENABLED,
    )


@router.post("/library/urls")
@limiter.limit("20/minute")
async def add_library_urls(
    request: Request,
    body: LibraryUrlsCreate,
    session: SessionDep,
    user: UserDep,
) -> LibraryUrlsCreateResponse:
    """Add web pages to the library and queue their fetch.

    Each address is accepted or rejected on its own (invalid, duplicate,
    over the library page budget), so one bad line in a pasted reading
    list does not block the others. Addresses are stored normalized, and
    compared normalized against the existing ones. 403 when web pages are
    turned off on this server.
    """
    ensure_url_sources_enabled()
    limits = url_limits(user)
    if len(body.urls) > limits.urls_per_add:
        raise HTTPException(
            status_code=400,
            detail=f"At most {limits.urls_per_add} web pages can be added at "
            f"once, got {len(body.urls)}",
        )
    validate_crawl_settings(body.crawl_depth, body.max_pages, limits)

    library = LibraryService(session)
    pool = library.get_or_create_url_pool(user)
    existing_urls = {
        normalize_library_url(library_url.url) for library_url in pool.library_urls
    }
    pages_used = sum(page_budget(library_url) for library_url in pool.library_urls)

    added: list[LibraryUrl] = []
    rejected: list[RejectedLibraryUrl] = []
    for raw_url in body.urls:
        if not raw_url.strip():
            continue
        try:
            url = validate_library_url(raw_url)
        except LibraryUrlRejectedError as e:
            rejected.append(
                RejectedLibraryUrl(url=e.url, reason=e.reason, detail=e.detail)
            )
            continue
        if url in existing_urls:
            rejected.append(
                RejectedLibraryUrl(
                    url=url,
                    reason=UrlRejectionReason.DUPLICATE,
                    detail="This web page is already in your library",
                )
            )
            continue

        library_url = LibraryUrl(
            datasource_id=pool.id,
            url=url,
            crawl_depth=body.crawl_depth,
            max_pages=body.max_pages,
        )
        if pages_used + page_budget(library_url) > limits.library_pages:
            rejected.append(
                RejectedLibraryUrl(
                    url=url,
                    reason=UrlRejectionReason.LIBRARY_FULL,
                    detail=f"Your library is limited to {limits.library_pages} "
                    f"web pages and {pages_used} are in use. Delete some to "
                    "add more.",
                )
            )
            continue

        session.add(library_url)
        added.append(library_url)
        existing_urls.add(url)
        pages_used += page_budget(library_url)

    session.commit()
    for library_url in added:
        session.refresh(library_url)

    if added:
        await publish_url_fetch(broker, session, pool, user, added)
    logger.info(
        "Added library web pages",
        extra={
            "user_id": str(user.id),
            "added_count": len(added),
            "rejected_count": len(rejected),
        },
    )

    return LibraryUrlsCreateResponse(
        added=[_build_url_info(library_url, []) for library_url in added],
        rejected=rejected,
    )


@router.post("/library/urls/{url_id}/refetch")
@limiter.limit("20/minute")
async def refetch_library_url(
    request: Request,
    url_id: UUID,
    session: SessionDep,
    user: UserDep,
) -> LinkedChatbotsSync:
    """Fetch a web page again now and sync every chatbot that uses it.

    Each chatbot sync fetches the page before indexing. A page no chatbot
    uses is only fetched. 403 when web pages are turned off on this server.
    """
    ensure_url_sources_enabled()
    library = LibraryService(session)
    library_url = library.get_owned_library_url(user, url_id)
    pool = library.get_owned_datasource(user, library_url.datasource_id, SourceType.URL)
    chatbots = library.get_chatbots_linking_url(url_id)
    return await _fetch_and_sync(session, user, pool, library_url, chatbots)


@router.patch("/library/urls/{url_id}")
@limiter.limit("20/minute")
async def update_library_url(
    request: Request,
    url_id: UUID,
    body: LibraryUrlUpdate,
    session: SessionDep,
    user: UserDep,
) -> LinkedChatbotsSync:
    """Change a web page's crawl depth and page cap, then fetch it again and
    sync every chatbot that uses it.

    400 when the new settings exceed the user's crawl caps, the library page
    budget, or the page budget of a chatbot linking the page; the budget
    refusals carry a code (URL_LIBRARY_BUDGET_EXCEEDED,
    URL_CHATBOT_BUDGET_EXCEEDED). Pages the new crawl no longer reaches leave
    the entry and the chatbots' indexes. 403 when web pages are turned off on
    this server.
    """
    ensure_url_sources_enabled()
    limits = url_limits(user)
    validate_crawl_settings(body.crawl_depth, body.max_pages, limits)

    library = LibraryService(session)
    library_url = library.get_owned_library_url(user, url_id)
    pool = library.get_owned_datasource(user, library_url.datasource_id, SourceType.URL)
    new_budget = crawl_page_budget(body.crawl_depth, body.max_pages)

    others = [u for u in pool.library_urls if u.id != url_id]
    library_pages = sum(page_budget(u) for u in others) + new_budget
    if library_pages > limits.library_pages:
        raise HTTPException(
            status_code=400,
            detail={
                "code": URL_LIBRARY_BUDGET_EXCEEDED,
                "message": f"Your library is limited to {limits.library_pages} "
                f"web pages, these settings would bring it to {library_pages}",
                "max": limits.library_pages,
            },
        )

    linked_by_url = library.get_linked_chatbots_by_url(pool.id)
    chatbots = linked_by_url.get(url_id, [])
    over_budget = [
        chatbot.name
        for chatbot in chatbots
        if new_budget + _chatbot_pages(chatbot.id, others, linked_by_url)
        > limits.chatbot_pages
    ]
    if over_budget:
        raise HTTPException(
            status_code=400,
            detail={
                "code": URL_CHATBOT_BUDGET_EXCEEDED,
                "message": f"A chatbot may use at most {limits.chatbot_pages} "
                f"web pages, these settings would exceed it for: "
                f"{', '.join(over_budget)}",
                "max": limits.chatbot_pages,
                "chatbots": over_budget,
            },
        )

    library_url.crawl_depth = body.crawl_depth
    library_url.max_pages = body.max_pages
    session.commit()
    logger.info(
        "Updated library web page crawl settings",
        extra={
            "url_id": str(url_id),
            "user_id": str(user.id),
            "crawl_depth": body.crawl_depth,
            "max_pages": body.max_pages,
        },
    )
    return await _fetch_and_sync(session, user, pool, library_url, chatbots)


def _chatbot_pages(
    chatbot_id: UUID,
    library_urls: list[LibraryUrl],
    linked_by_url: dict[UUID, list[Chatbot]],
) -> int:
    """Page budget of the web pages among ``library_urls`` the chatbot links."""
    return sum(
        page_budget(library_url)
        for library_url in library_urls
        if any(c.id == chatbot_id for c in linked_by_url.get(library_url.id, []))
    )


async def _fetch_and_sync(
    session: Session,
    user: User,
    pool: DataSource,
    library_url: LibraryUrl,
    chatbots: list[Chatbot],
) -> LinkedChatbotsSync:
    """Sync the chatbots using the page, each sync fetching it first; a page
    no chatbot uses is only fetched."""
    if chatbots:
        return await sync_linked_chatbots(session, user, chatbots)

    await publish_url_fetch(broker, session, pool, user, [library_url])
    return LinkedChatbotsSync(chatbots_syncing=[], sync_errors=[])


@router.get("/library/urls/{url_id}/pages/{page_id}/content")
def get_library_url_page_content(
    url_id: UUID,
    page_id: UUID,
    session: SessionDep,
    user: UserDep,
) -> LibraryUrlPageContent:
    """Extracted markdown of one fetched page, read from the entry's prefix.

    Only a usable page has stored markdown; a failed page answers 404.
    """
    library_url = LibraryService(session).get_owned_library_url(user, url_id)
    page = next((p for p in library_url.pages if p.id == page_id), None)
    if page is None:
        raise HTTPException(status_code=404, detail="Page not found")
    if page.failure_reason is not None:
        raise HTTPException(
            status_code=404,
            detail=f"Page {page.url} could not be fetched ({page.failure_reason}), "
            "no content is stored for it",
        )

    prefix = get_library_url_path(user.id, library_url.datasource_id, url_id)
    return LibraryUrlPageContent(
        id=page.id,
        url=page.url,
        content=read_stored_text(f"{prefix}/{page.file_id}.md"),
    )


@router.delete("/library/urls/{url_id}")
def delete_library_url(
    url_id: UUID,
    session: SessionDep,
    user: UserDep,
) -> dict[str, Any]:
    """Delete a library web page. Refused while any chatbot still links it."""
    library = LibraryService(session)
    library_url = library.get_owned_library_url(user, url_id)

    linked_chatbots = library.get_chatbots_linking_url(url_id)
    if linked_chatbots:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Cannot delete web page. It is used by chatbots.",
                "linked_chatbots": [chatbot.name for chatbot in linked_chatbots],
                "chatbot_count": len(linked_chatbots),
                "suggestion": "Unlink the web page from those chatbots first.",
            },
        )

    # storage first so a failure surfaces before the row disappears
    content_prefix = (
        f"{get_library_url_path(user.id, library_url.datasource_id, url_id)}/"
    )
    _, storage_errors = StorageManager().delete_prefix(content_prefix)
    if storage_errors:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to delete stored pages under {content_prefix}: "
            f"{storage_errors}",
        )

    session.delete(library_url)
    session.commit()
    logger.info(
        "Deleted library web page",
        extra={"url_id": str(url_id), "user_id": str(user.id)},
    )

    return {"message": "Web page deleted successfully", "url_id": str(url_id)}
