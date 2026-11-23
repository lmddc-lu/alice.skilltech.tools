"""Library web pages: validation, page budgets, fetch jobs and fetch reports.

A library web page is fetched by the sync worker through a self-hosted
Firecrawl server, as a metadata sync of the user's URL pool
(``operation: sync_metadata`` with a ``urls`` list). The worker stores the
markdown of every usable page under the entry's storage prefix and
reports each entry back on ``metadata_sync_jobs_completed`` as
``url_entries``; ``apply_fetch_report`` turns that report into the
entry's state and its LibraryUrlPage rows.

A fetch runs when a page is added, when the user asks for it again, and
before every ingestion of a chatbot that uses the page (IndexingService
defers the ingestion behind it, like a Moodle metadata refresh).

Validation is https-only on top of the SSRF checks in
app.services.url_validation: a page fetched over plain http can be
rewritten in transit. Private destinations are refused for everyone,
admins included, because the fetcher runs on its own server and could
not reach them anyway.

With URL_SOURCES_ENABLED off (a deployment without Firecrawl), nothing is
added or fetched; syncs index the pages stored so far.
"""

import json
import logging
from typing import Any
from urllib.parse import urlparse, urlsplit, urlunsplit
from uuid import UUID

from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError
from sqlmodel import Session, select

from app.core.config import settings
from app.models.enums import (
    SourceType,
    UrlFetchStatus,
    UrlPageFailureReason,
    UrlRejectionReason,
    UserRole,
)
from app.models.tables import DataSource, LibraryUrl, LibraryUrlPage, User
from app.services.url_validation import (
    PrivateAddressError,
    UnresolvableHostError,
    UrlValidationError,
    validate_moodle_url,
)

logger = logging.getLogger(__name__)


class UrlLimits(BaseModel):
    """Crawl caps and page budgets of one user's web pages.

    Page budgets count a single-page entry as 1 and a crawl as its
    max_pages, so the budget is known when the entry is added, before
    anything is fetched.
    """

    model_config = ConfigDict(frozen=True)

    # link hops a crawl may follow from its start page
    max_crawl_depth: int
    # page cap a single crawl may ask for
    max_crawl_pages: int
    # pages the web pages linked to one chatbot may produce together
    chatbot_pages: int
    # pages all web pages of the library may produce together
    library_pages: int
    # addresses one add request may carry
    urls_per_add: int


def url_limits(user: User) -> UrlLimits:
    """Web page limits of the user from settings: the URL_ADMIN_* values for
    admins, the URL_* values for everyone else."""
    if user.role == UserRole.ADMIN:
        return UrlLimits(
            max_crawl_depth=settings.URL_ADMIN_CRAWL_MAX_DEPTH,
            max_crawl_pages=settings.URL_ADMIN_CRAWL_MAX_PAGES,
            chatbot_pages=settings.URL_ADMIN_CHATBOT_MAX_PAGES,
            library_pages=settings.URL_ADMIN_LIBRARY_MAX_PAGES,
            urls_per_add=settings.URL_ADD_MAX_URLS,
        )
    return UrlLimits(
        max_crawl_depth=settings.URL_CRAWL_MAX_DEPTH,
        max_crawl_pages=settings.URL_CRAWL_MAX_PAGES,
        chatbot_pages=settings.URL_CHATBOT_MAX_PAGES,
        library_pages=settings.URL_LIBRARY_MAX_PAGES,
        urls_per_add=settings.URL_ADD_MAX_URLS,
    )


# Codes of the 400 refusing new crawl settings that exceed a page budget, so
# the frontend can say so in the user's language. The detail also carries
# ``max`` and, for a chatbot budget, the ``chatbots`` it would exceed.
URL_CHATBOT_BUDGET_EXCEEDED = "url_chatbot_budget_exceeded"
URL_LIBRARY_BUDGET_EXCEEDED = "url_library_budget_exceeded"


class FetchedPageReport(BaseModel):
    """One page of a fetched entry, as the worker reports it."""

    url: str
    file_id: str
    title: str | None
    failure_reason: UrlPageFailureReason | None
    failure_detail: str | None
    content_type: str | None
    char_count: int
    excerpt: str | None
    content_hash: str | None


class UrlEntryFetchReport(BaseModel):
    """Outcome of fetching one library web page entry.

    ``pages`` is None when the entry produced no usable page: the worker
    then keeps the previously stored pages, and so do we.
    """

    url_id: UUID
    fetched_at: AwareDatetime
    failure_reason: UrlPageFailureReason | None
    failure_detail: str | None
    title: str | None
    pages: list[FetchedPageReport] | None


def ensure_url_sources_enabled() -> None:
    """Raise HTTPException(403) when web pages are turned off on this server
    (URL_SOURCES_ENABLED=false), before anything is added or fetched."""
    if not settings.URL_SOURCES_ENABLED:
        raise HTTPException(
            status_code=403,
            detail="Web pages are turned off on this server "
            "(URL_SOURCES_ENABLED=false)",
        )


def url_display_name(url: str) -> str:
    """Human-readable name for a URL: scheme and trailing slash stripped."""
    parsed = urlparse(url)
    name = f"{parsed.netloc}{parsed.path}".rstrip("/") or url
    return name[:80]


class LibraryUrlRejectedError(ValueError):
    """A pasted address cannot be added; ``reason`` is shown translated and
    ``detail`` is the technical cause."""

    def __init__(self, url: str, reason: UrlRejectionReason, detail: str):
        super().__init__(f"{reason.value} for {url!r}: {detail}")
        self.url = url
        self.reason = reason
        self.detail = detail


def normalize_library_url(url: str) -> str:
    """Canonical form of a web page address, used to store it and to spot
    duplicates: scheme and host lowercased, the default https port and the
    #fragment dropped, an empty path written as "/". Path and query are kept
    as typed, since servers may treat their case as meaningful.
    """
    parts = urlsplit(url)
    host = parts.hostname or ""
    netloc = host if parts.port in (None, 443) else f"{host}:{parts.port}"
    return urlunsplit(
        (parts.scheme.lower(), netloc, parts.path or "/", parts.query, "")
    )


def validate_library_url(url: str) -> str:
    """Validate one user-supplied web page address and return its normalized
    form (see normalize_library_url).

    Raises LibraryUrlRejectedError so the reason surfaces next to the pasted
    line instead of failing later in the worker.
    """
    candidate = url.strip()
    if not candidate:
        raise LibraryUrlRejectedError(
            candidate, UrlRejectionReason.INVALID_URL, "URL must not be empty"
        )

    if len(candidate) > settings.URL_MAX_LENGTH:
        raise LibraryUrlRejectedError(
            candidate,
            UrlRejectionReason.TOO_LONG,
            f"URL is {len(candidate)} characters long, the limit is "
            f"{settings.URL_MAX_LENGTH}",
        )

    parsed = urlparse(candidate)
    if parsed.scheme != "https":
        raise LibraryUrlRejectedError(
            candidate,
            UrlRejectionReason.NOT_HTTPS,
            f"Only https URLs are allowed, got {candidate!r}",
        )

    # the credentials would be stored, shown in the library and sent to the
    # fetcher; the detail leaves them out
    if parsed.username is not None or parsed.password is not None:
        raise LibraryUrlRejectedError(
            candidate,
            UrlRejectionReason.HAS_CREDENTIALS,
            f"URLs with a user name or password are not allowed (host "
            f"{parsed.hostname!r})",
        )

    # reading the port raises ValueError when it is out of range or not a
    # number, which the SSRF check below would let escape
    try:
        _ = parsed.port
    except ValueError as e:
        raise LibraryUrlRejectedError(
            candidate, UrlRejectionReason.INVALID_URL, f"Invalid port: {e}"
        )

    try:
        validate_moodle_url(candidate, allow_private_networks=False)
    except UnresolvableHostError as e:
        raise LibraryUrlRejectedError(
            candidate, UrlRejectionReason.UNRESOLVABLE, str(e)
        )
    except PrivateAddressError as e:
        raise LibraryUrlRejectedError(
            candidate, UrlRejectionReason.PRIVATE_ADDRESS, str(e)
        )
    except UrlValidationError as e:
        raise LibraryUrlRejectedError(candidate, UrlRejectionReason.INVALID_URL, str(e))

    return normalize_library_url(candidate)


def validate_crawl_settings(
    crawl_depth: int, max_pages: int, limits: UrlLimits
) -> None:
    """Raise HTTPException(400) unless the depth and page cap fit together
    and within the user's limits."""
    if not 0 <= crawl_depth <= limits.max_crawl_depth:
        raise HTTPException(
            status_code=400,
            detail=f"crawl_depth must be between 0 and {limits.max_crawl_depth}, "
            f"got {crawl_depth}",
        )
    if crawl_depth == 0 and max_pages != 1:
        raise HTTPException(
            status_code=400,
            detail=f"A single page (crawl_depth 0) has max_pages 1, got {max_pages}",
        )
    if not 1 <= max_pages <= limits.max_crawl_pages:
        raise HTTPException(
            status_code=400,
            detail=f"max_pages must be between 1 and {limits.max_crawl_pages}, "
            f"got {max_pages}",
        )


def crawl_page_budget(crawl_depth: int, max_pages: int) -> int:
    """Pages an entry may produce: 1 for a single page, max_pages for a crawl."""
    return 1 if crawl_depth == 0 else max_pages


def page_budget(library_url: LibraryUrl) -> int:
    """Pages a library entry may produce, see crawl_page_budget."""
    return crawl_page_budget(library_url.crawl_depth, library_url.max_pages)


def prepare_url_fetch_job(
    session: Session, pool: DataSource, user: User, library_urls: list[LibraryUrl]
) -> dict[str, Any]:
    """Mark the entries as fetching and build the worker message fetching them."""
    if pool.source_type != SourceType.URL:
        raise ValueError(f"Datasource {pool.id} is not a URL pool")
    for library_url in library_urls:
        if library_url.datasource_id != pool.id:
            raise ValueError(
                f"Library URL {library_url.id} does not belong to pool {pool.id}"
            )
        library_url.fetch_status = UrlFetchStatus.FETCHING
    session.commit()

    return {
        "operation": "sync_metadata",
        "datasource_id": str(pool.id),
        "source_type": SourceType.URL,
        "owner_id": str(user.id),
        "owner_email": user.email,
        "owner_role": user.role,
        "force": True,
        "urls": [
            {
                "url_id": str(library_url.id),
                "url": library_url.url,
                "crawl_depth": library_url.crawl_depth,
                "max_pages": library_url.max_pages,
            }
            for library_url in library_urls
        ],
    }


async def publish_url_fetch(
    broker: Any,
    session: Session,
    pool: DataSource,
    user: User,
    library_urls: list[LibraryUrl],
) -> None:
    """Queue a fetch of the entries now, outside of any ingestion.

    Raises HTTPException(503) when the job cannot be queued, after marking
    the entries failed so they do not stay in the fetching state.
    """
    fetch_job = prepare_url_fetch_job(session, pool, user, library_urls)
    try:
        await broker.publish(json.dumps(fetch_job), routing_key="metadata_sync_jobs")
    except Exception as e:
        apply_fetch_failure(
            session,
            pool.id,
            [library_url.id for library_url in library_urls],
            f"Could not queue the fetch: {e}",
        )
        raise HTTPException(
            status_code=503,
            detail=f"Could not queue the fetch of {len(library_urls)} web page(s): {e}",
        )
    logger.info(
        "Queued web page fetch",
        extra={"datasource_id": str(pool.id), "url_count": len(library_urls)},
    )


def apply_fetch_report(
    session: Session, datasource_id: UUID, raw_entries: list[object]
) -> None:
    """Store the worker's per-entry fetch outcome on the entries and their pages.

    Raises ValueError on a malformed report instead of storing part of it.
    Entries deleted while their fetch ran are skipped.
    """
    try:
        reports = [UrlEntryFetchReport.model_validate(entry) for entry in raw_entries]
    except ValidationError as e:
        raise ValueError(
            f"Malformed URL fetch report for datasource {datasource_id}: {e}"
        )

    for report in reports:
        library_url = session.get(LibraryUrl, report.url_id)
        if library_url is None or library_url.datasource_id != datasource_id:
            logger.warning(
                "Fetch report for a library URL that is gone",
                extra={
                    "url_id": str(report.url_id),
                    "datasource_id": str(datasource_id),
                },
            )
            continue
        _apply_entry_report(library_url, report)

    session.commit()


def apply_fetch_failure(
    session: Session, datasource_id: UUID, url_ids: list[UUID], error: str
) -> None:
    """Mark entries failed when their whole fetch job failed in the worker."""
    for url_id in url_ids:
        library_url = session.get(LibraryUrl, url_id)
        if library_url is None or library_url.datasource_id != datasource_id:
            continue
        library_url.fetch_status = UrlFetchStatus.FAILED
        library_url.failure_reason = UrlPageFailureReason.FETCH_FAILED
        library_url.failure_detail = error
    session.commit()


def fail_interrupted_fetches(session: Session) -> list[LibraryUrl]:
    """Mark every entry still fetching as failed. Called at API startup.

    A worker acknowledges a message when it claims it, so a restart during a
    fetch loses the message, and nothing else moves the entry out of
    fetching (the library also disables its refetch and edit buttons then).
    A fetch that is in fact still running reports back later and overwrites
    this state, as every fetch report does.
    """
    interrupted = list(
        session.exec(
            select(LibraryUrl).where(LibraryUrl.fetch_status == UrlFetchStatus.FETCHING)
        )
    )
    for library_url in interrupted:
        library_url.fetch_status = UrlFetchStatus.FAILED
        library_url.failure_reason = UrlPageFailureReason.FETCH_FAILED
        library_url.failure_detail = (
            "The fetch was interrupted by a restart, fetch the page again"
        )
    if interrupted:
        session.commit()
        logger.info(
            "Startup: marked interrupted web page fetches failed",
            extra={"url_ids": [str(u.id) for u in interrupted]},
        )
    return interrupted


def _apply_entry_report(library_url: LibraryUrl, report: UrlEntryFetchReport) -> None:
    library_url.failure_reason = report.failure_reason
    library_url.failure_detail = report.failure_detail

    # a failed fetch keeps the previous pages, so the fetch date stays the
    # one of the copy the chatbots still read
    if report.pages is None:
        library_url.fetch_status = UrlFetchStatus.FAILED
        return

    library_url.fetch_status = UrlFetchStatus.READY
    library_url.last_fetched_at = report.fetched_at
    library_url.title = report.title

    # rows are updated in place, matched by address: replacing the list
    # would insert the new rows before the old ones are deleted and break
    # the (entry, url) unique constraint
    old_pages = {page.url: page for page in library_url.pages}
    reported_urls = {page_report.url for page_report in report.pages}
    if len(reported_urls) != len(report.pages):
        raise ValueError(
            f"Fetch report for library URL {library_url.id} lists a page twice"
        )

    entry_changed = set(old_pages) != reported_urls
    for url, old_page in old_pages.items():
        if url not in reported_urls:
            library_url.pages.remove(old_page)

    for page_report in report.pages:
        page = old_pages.get(page_report.url)
        if page is None:
            page = LibraryUrlPage(
                library_url_id=library_url.id,
                url=page_report.url,
                file_id=page_report.file_id,
                last_fetched_at=report.fetched_at,
            )
            library_url.pages.append(page)
            page_changed = True
        else:
            page_changed = page.content_hash != page_report.content_hash
        entry_changed = entry_changed or page_changed

        page.file_id = page_report.file_id
        page.title = page_report.title
        page.failure_reason = page_report.failure_reason
        page.failure_detail = page_report.failure_detail
        page.content_type = page_report.content_type
        page.char_count = page_report.char_count
        page.excerpt = page_report.excerpt
        page.content_hash = page_report.content_hash
        page.last_fetched_at = report.fetched_at
        if page_changed:
            page.last_changed_at = report.fetched_at

    if entry_changed or library_url.last_changed_at is None:
        library_url.last_changed_at = report.fetched_at
