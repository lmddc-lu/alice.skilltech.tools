"""Tests for library web page sources.

Covers the paths a teacher goes through: pasting a list of addresses
(each accepted or rejected on its own, then fetched), the worker's fetch
report landing on the entry and its pages, a failed fetch keeping the
pages already stored, a chatbot sync fetching only the pages its
knowledge base selects before ingestion, and a refetch from the library
syncing the chatbots that use the page.
"""

from __future__ import annotations

import asyncio
import json
import socket
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from app.api_v2.routes.library import urls as urls_routes
from app.api_v2.routes.library.schemas import (
    LibraryUrlsCreate,
    LibraryUrlsCreateResponse,
    LibraryUrlUpdate,
    LinkedChatbotsSync,
)
from app.core.broker import broker as shared_broker
from app.core.config import settings
from app.models.enums import (
    ChatbotPersonaType,
    SourceType,
    UrlFetchStatus,
    UrlPageFailureReason,
    UrlRejectionReason,
)
from app.models.tables import (
    Chatbot,
    DataSource,
    KnowledgeBase,
    KnowledgeBaseDatasourceLink,
    LibraryUrl,
    User,
)
from app.services.datasource_service import DatasourceService
from app.services.indexing_service import IndexingService
from app.services.selection_service import SelectionService
from app.services.url_sources import (
    URL_CHATBOT_BUDGET_EXCEEDED,
    LibraryUrlRejectedError,
    fail_interrupted_fetches,
    url_display_name,
    url_limits,
    validate_crawl_settings,
    validate_library_url,
)


def _gai(*addrs: str) -> list[tuple[None, None, None, None, tuple[str, int]]]:
    """Build a getaddrinfo-shaped list with the given IPv4 addresses."""
    return [(None, None, None, None, (addr, 0)) for addr in addrs]


def _public_dns() -> AbstractContextManager[MagicMock]:
    return patch("socket.getaddrinfo", return_value=_gai("93.184.216.34"))


def _add_urls(
    db: Session, user: User, body: LibraryUrlsCreate, broker: AsyncMock
) -> LibraryUrlsCreateResponse:
    """Call the add route as FastAPI would, past its rate-limit decorator."""
    handler = urls_routes.add_library_urls.__wrapped__
    with patch.object(shared_broker, "publish", broker.publish), _public_dns():
        response: LibraryUrlsCreateResponse = asyncio.run(
            handler(MagicMock(), body, db, user)
        )
        return response


def _report(
    url_id: UUID,
    pages: list[dict[str, object]] | None,
    failure_reason: UrlPageFailureReason | None,
    fetched_at: datetime,
) -> dict[str, object]:
    return {
        "url_id": str(url_id),
        "fetched_at": fetched_at.isoformat(),
        "failure_reason": failure_reason,
        "failure_detail": "SCRAPE_ALL_ENGINES_FAILED: refused"
        if failure_reason
        else None,
        "title": "Zollverein" if pages else None,
        "pages": pages,
    }


def _page(
    url: str, content_hash: str | None, failure_reason: UrlPageFailureReason | None
) -> dict[str, object]:
    return {
        "url": url,
        "file_id": f"url-{abs(hash(url)) % 10**16:016d}",
        "title": "Zollverein",
        "failure_reason": failure_reason,
        "failure_detail": None,
        "content_type": "text/html" if content_hash else None,
        "char_count": 1200 if content_hash else 0,
        "excerpt": "Der Zollverein" if content_hash else None,
        "content_hash": content_hash,
    }


DAY_1 = datetime(2026, 9, 30, 10, 0, tzinfo=UTC)
DAY_2 = datetime(2026, 10, 1, 10, 0, tzinfo=UTC)
DAY_3 = datetime(2026, 10, 2, 10, 0, tzinfo=UTC)


class TestValidation:
    def test_accepts_public_https_url_and_strips_whitespace(self) -> None:
        with _public_dns():
            assert (
                validate_library_url("  https://example.com/a  ")
                == "https://example.com/a"
            )

    @pytest.mark.parametrize(
        ("url", "reason"),
        [
            ("http://example.com/page", UrlRejectionReason.NOT_HTTPS),
            ("ftp://example.com/file", UrlRejectionReason.NOT_HTTPS),
            ("   ", UrlRejectionReason.INVALID_URL),
        ],
    )
    def test_rejects_non_https_and_empty(
        self, url: str, reason: UrlRejectionReason
    ) -> None:
        with pytest.raises(LibraryUrlRejectedError) as ei:
            validate_library_url(url)
        assert ei.value.reason == reason

    @pytest.mark.parametrize(
        ("url", "reason"),
        [
            ("https://user:secret@example.com/", UrlRejectionReason.HAS_CREDENTIALS),
            ("https://example.com:99999/", UrlRejectionReason.INVALID_URL),
            ("https://example.com/" + "a" * 2048, UrlRejectionReason.TOO_LONG),
        ],
    )
    def test_rejects_credentials_bad_port_and_overlong(
        self, url: str, reason: UrlRejectionReason
    ) -> None:
        with _public_dns(), pytest.raises(LibraryUrlRejectedError) as ei:
            validate_library_url(url)
        assert ei.value.reason == reason
        assert "secret" not in ei.value.detail

    @pytest.mark.parametrize(
        ("url", "normalized"),
        [
            (
                "https://EN.Example.COM:443/Wiki/Page#Intro",
                "https://en.example.com/Wiki/Page",
            ),
            ("https://example.com", "https://example.com/"),
            ("https://example.com:8443/a?q=1", "https://example.com:8443/a?q=1"),
        ],
    )
    def test_returns_the_normalized_address(self, url: str, normalized: str) -> None:
        with _public_dns():
            assert validate_library_url(url) == normalized

    def test_rejects_private_destination(self) -> None:
        with patch("socket.getaddrinfo", return_value=_gai("10.0.0.5")):
            with pytest.raises(LibraryUrlRejectedError) as ei:
                validate_library_url("https://internal.test/page")
        assert ei.value.reason == UrlRejectionReason.PRIVATE_ADDRESS

    def test_rejects_unresolvable_host(self) -> None:
        with patch(
            "socket.getaddrinfo",
            side_effect=socket.gaierror(-2, "Name or service not known"),
        ):
            with pytest.raises(LibraryUrlRejectedError) as ei:
                validate_library_url("https://nowhere.example.lu/page")
        assert ei.value.reason == UrlRejectionReason.UNRESOLVABLE
        # the technical cause stays available for the tooltip
        assert "Name or service not known" in ei.value.detail

    @pytest.mark.parametrize(("depth", "pages"), [(0, 5), (3, 10), (1, 26), (1, 0)])
    def test_rejects_crawl_settings_out_of_range(
        self, depth: int, pages: int, test_user: User
    ) -> None:
        with pytest.raises(HTTPException):
            validate_crawl_settings(depth, pages, url_limits(test_user))

    def test_display_name_strips_scheme_and_truncates(self) -> None:
        assert url_display_name("https://example.com/a/b/") == "example.com/a/b"
        assert len(url_display_name("https://example.com/" + "x" * 200)) == 80


class TestAddUrls:
    def test_pasted_list_adds_valid_lines_and_queues_one_fetch(
        self, db: Session, test_user: User
    ) -> None:
        broker = AsyncMock()
        body = LibraryUrlsCreate(
            urls=[
                "https://docs.example.com/guide/",
                "http://insecure.example.com/",
                "",
                "https://docs.example.com/guide/",
            ],
            crawl_depth=1,
            max_pages=25,
        )

        response = _add_urls(db, test_user, body, broker)

        assert [entry.url for entry in response.added] == [
            "https://docs.example.com/guide/"
        ]
        assert [(r.url, r.reason) for r in response.rejected] == [
            ("http://insecure.example.com/", UrlRejectionReason.NOT_HTTPS),
            ("https://docs.example.com/guide/", UrlRejectionReason.DUPLICATE),
        ]
        broker.publish.assert_awaited_once()
        message = json.loads(broker.publish.await_args.args[0])
        assert broker.publish.await_args.kwargs["routing_key"] == "metadata_sync_jobs"
        assert message["source_type"] == SourceType.URL
        assert message["urls"] == [
            {
                "url_id": str(response.added[0].id),
                "url": "https://docs.example.com/guide/",
                "crawl_depth": 1,
                "max_pages": 25,
            }
        ]
        stored = db.get(LibraryUrl, response.added[0].id)
        assert stored is not None and stored.fetch_status == UrlFetchStatus.FETCHING

    def test_same_page_written_differently_is_a_duplicate(
        self, db: Session, test_user: User
    ) -> None:
        # stored as typed before addresses were normalized
        _url_entry(db, test_user, "https://example.com", 0, 1)
        body = LibraryUrlsCreate(
            urls=["https://EXAMPLE.com/#top", "https://example.com:443/"],
            crawl_depth=0,
            max_pages=1,
        )

        response = _add_urls(db, test_user, body, AsyncMock())

        assert response.added == []
        assert [r.reason for r in response.rejected] == [
            UrlRejectionReason.DUPLICATE,
            UrlRejectionReason.DUPLICATE,
        ]

    def test_more_addresses_than_one_add_allows_are_refused(
        self, db: Session, test_user: User
    ) -> None:
        limit = url_limits(test_user).urls_per_add
        body = LibraryUrlsCreate(
            urls=[f"https://site{i}.example.com/" for i in range(limit + 1)],
            crawl_depth=0,
            max_pages=1,
        )

        with pytest.raises(HTTPException) as ei:
            _add_urls(db, test_user, body, AsyncMock())

        assert ei.value.status_code == 400

    def test_nothing_is_added_when_web_pages_are_turned_off(
        self, db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "URL_SOURCES_ENABLED", False)
        broker = AsyncMock()
        body = LibraryUrlsCreate(
            urls=["https://example.com/"], crawl_depth=0, max_pages=1
        )

        with pytest.raises(HTTPException) as ei:
            _add_urls(db, test_user, body, broker)

        assert ei.value.status_code == 403
        assert db.exec(select(LibraryUrl)).all() == []
        broker.publish.assert_not_awaited()

    def test_library_page_budget_rejects_the_overflow(
        self, db: Session, test_user: User
    ) -> None:
        crawls = url_limits(test_user).library_pages // 25
        body = LibraryUrlsCreate(
            urls=[f"https://site{i}.example.com/" for i in range(crawls + 1)],
            crawl_depth=1,
            max_pages=25,
        )

        response = _add_urls(db, test_user, body, AsyncMock())

        assert len(response.added) == crawls
        assert [r.url for r in response.rejected] == [
            f"https://site{crawls}.example.com/"
        ]

    def test_admin_crawls_deeper_and_larger_than_a_user(
        self, db: Session, test_user: User, admin_user: User
    ) -> None:
        admin_limits = url_limits(admin_user)
        body = LibraryUrlsCreate(
            urls=["https://docs.example.com/guide/"],
            crawl_depth=admin_limits.max_crawl_depth,
            max_pages=admin_limits.max_crawl_pages,
        )

        with pytest.raises(HTTPException) as ei:
            _add_urls(db, test_user, body, AsyncMock())
        assert ei.value.status_code == 400

        response = _add_urls(db, admin_user, body, AsyncMock())
        assert [entry.max_pages for entry in response.added] == [
            admin_limits.max_crawl_pages
        ]

    def test_unqueued_fetch_marks_the_entries_failed(
        self, db: Session, test_user: User
    ) -> None:
        broker = AsyncMock()
        broker.publish.side_effect = ConnectionError("broker down")
        body = LibraryUrlsCreate(
            urls=["https://example.com/a"], crawl_depth=0, max_pages=1
        )

        with pytest.raises(HTTPException) as ei:
            _add_urls(db, test_user, body, broker)

        assert ei.value.status_code == 503
        (library_url,) = db.exec(select(LibraryUrl)).all()
        assert library_url.fetch_status == UrlFetchStatus.FAILED


class TestFetchReport:
    @pytest.fixture
    def entry(self, db: Session, test_user: User) -> LibraryUrl:
        pool = DataSource(
            name="Library web pages", source_type=SourceType.URL, owner_id=test_user.id
        )
        db.add(pool)
        db.commit()
        library_url = LibraryUrl(
            datasource_id=pool.id,
            url="https://docs.example.com/guide/",
            crawl_depth=1,
            max_pages=25,
            fetch_status=UrlFetchStatus.FETCHING,
        )
        db.add(library_url)
        db.commit()
        db.refresh(library_url)
        return library_url

    def _complete(
        self, db: Session, entry: LibraryUrl, reports: list[dict[str, object]]
    ) -> None:
        DatasourceService(db).handle_metadata_sync_completion(
            {"datasource_id": str(entry.datasource_id), "url_entries": reports}
        )
        db.refresh(entry)

    def test_report_stores_pages_and_tracks_changes(
        self, db: Session, entry: LibraryUrl
    ) -> None:
        start, child, gone = entry.url, f"{entry.url}a", f"{entry.url}gone"
        first_pages = [
            _page(start, "h1", None),
            _page(gone, None, UrlPageFailureReason.NOT_FOUND),
        ]
        self._complete(db, entry, [_report(entry.id, first_pages, None, DAY_1)])
        assert entry.fetch_status == UrlFetchStatus.READY
        assert entry.title == "Zollverein"
        assert len(entry.pages) == 2
        first_changed_at = entry.last_changed_at
        assert first_changed_at is not None

        # same content: nothing moved, the change date stays
        self._complete(db, entry, [_report(entry.id, first_pages, None, DAY_2)])
        assert entry.last_changed_at == first_changed_at
        assert entry.last_fetched_at is not None
        assert entry.last_fetched_at > first_changed_at

        # a new page appears and the missing one is gone: the entry changed
        second_pages = [_page(start, "h1", None), _page(child, "h2", None)]
        self._complete(db, entry, [_report(entry.id, second_pages, None, DAY_3)])
        assert entry.last_changed_at == entry.last_fetched_at
        assert sorted(page.url for page in entry.pages) == [start, child]

    def test_fetch_interrupted_by_a_restart_fails_until_its_report_lands(
        self, db: Session, entry: LibraryUrl
    ) -> None:
        # the restart lost the fetch message: nothing else leaves "fetching"
        assert [u.id for u in fail_interrupted_fetches(db)] == [entry.id]
        db.refresh(entry)
        assert entry.fetch_status == UrlFetchStatus.FAILED
        assert entry.failure_reason == UrlPageFailureReason.FETCH_FAILED

        # a fetch that survived an API-only restart still reports back
        pages = [_page(entry.url, "h1", None)]
        self._complete(db, entry, [_report(entry.id, pages, None, DAY_1)])
        assert entry.fetch_status == UrlFetchStatus.READY
        assert entry.failure_reason is None

    def test_failed_fetch_keeps_the_stored_pages(
        self, db: Session, entry: LibraryUrl
    ) -> None:
        pages = [_page(entry.url, "h1", None)]
        self._complete(db, entry, [_report(entry.id, pages, None, DAY_1)])

        self._complete(
            db,
            entry,
            [_report(entry.id, None, UrlPageFailureReason.BLOCKED, DAY_2)],
        )

        assert entry.fetch_status == UrlFetchStatus.FAILED
        assert entry.failure_reason == UrlPageFailureReason.BLOCKED
        assert [page.url for page in entry.pages] == [entry.url]
        assert entry.last_fetched_at == DAY_1

    def test_malformed_report_is_refused(self, db: Session, entry: LibraryUrl) -> None:
        with pytest.raises(ValueError, match="Malformed"):
            self._complete(db, entry, [{"url_id": str(entry.id)}])

    def test_failed_job_marks_its_entries_failed(
        self, db: Session, entry: LibraryUrl
    ) -> None:
        DatasourceService(db).handle_metadata_sync_failure(
            {
                "datasource_id": str(entry.datasource_id),
                "error": "worker crashed",
                "url_ids": [str(entry.id)],
            }
        )
        db.refresh(entry)

        assert entry.fetch_status == UrlFetchStatus.FAILED
        assert entry.failure_detail == "worker crashed"

    def test_page_content_is_read_from_the_entry_prefix(
        self, db: Session, test_user: User, entry: LibraryUrl
    ) -> None:
        missing = f"{entry.url}gone"
        pages = [
            _page(entry.url, "h1", None),
            _page(missing, None, UrlPageFailureReason.NOT_FOUND),
        ]
        self._complete(db, entry, [_report(entry.id, pages, None, DAY_1)])
        by_url = {page.url: page for page in entry.pages}
        usable = by_url[entry.url]

        with patch.object(
            urls_routes, "read_stored_text", return_value="# Guide"
        ) as read:
            content = urls_routes.get_library_url_page_content(
                entry.id, usable.id, db, test_user
            )
        assert content.content == "# Guide"
        (storage_path,) = read.call_args.args
        assert storage_path.endswith(
            f"/connections/{entry.datasource_id}/urls/{entry.id}/{usable.file_id}.md"
        )

        # a failed page has nothing stored
        with pytest.raises(HTTPException) as ei:
            urls_routes.get_library_url_page_content(
                entry.id, by_url[missing].id, db, test_user
            )
        assert ei.value.status_code == 404


def _kb_linking_a_page(
    db: Session, user: User
) -> tuple[KnowledgeBase, DataSource, LibraryUrl]:
    """A knowledge base whose URL link selects one of two pool entries and an
    id missing from the pool."""
    pool = DataSource(
        name="Library web pages", source_type=SourceType.URL, owner_id=user.id
    )
    kb = KnowledgeBase(name="kb", user_id=user.id)
    db.add(pool)
    db.add(kb)
    db.commit()
    selected = LibraryUrl(datasource_id=pool.id, url="https://a.example.com/")
    other = LibraryUrl(datasource_id=pool.id, url="https://b.example.com/")
    db.add(selected)
    db.add(other)
    db.commit()
    db.add(
        KnowledgeBaseDatasourceLink(
            knowledge_base_id=kb.id,
            datasource_id=pool.id,
            selection=SelectionService.serialize_selections(
                SelectionService.build_url_selections([selected.id, uuid4()])
            ),
        )
    )
    db.commit()
    return kb, pool, selected


def test_sync_fetches_only_the_pages_the_knowledge_base_selects(
    db: Session, test_user: User
) -> None:
    kb, pool, selected = _kb_linking_a_page(db, test_user)
    broker = AsyncMock()

    links = IndexingService._get_links_to_refresh(db, kb.id)
    published = asyncio.run(
        IndexingService(broker)._publish_metadata_sync_for_datasources(
            db, links, test_user
        )
    )

    assert published == [pool.id]
    message = json.loads(broker.publish.await_args.args[0])
    assert [entry["url_id"] for entry in message["urls"]] == [str(selected.id)]


def test_sync_indexes_stored_pages_without_fetching_when_turned_off(
    db: Session, test_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "URL_SOURCES_ENABLED", False)
    kb, _, _ = _kb_linking_a_page(db, test_user)
    broker = AsyncMock()

    links = IndexingService._get_links_to_refresh(db, kb.id)
    published = asyncio.run(
        IndexingService(broker)._publish_metadata_sync_for_datasources(
            db, links, test_user
        )
    )

    # nothing to wait for: the ingestion is published right away
    assert published == []
    broker.publish.assert_not_awaited()


def _url_entry(
    db: Session, user: User, url: str, crawl_depth: int, max_pages: int
) -> LibraryUrl:
    """A web page in the user's URL pool, creating the pool on first use."""
    pool = db.exec(
        select(DataSource)
        .where(DataSource.owner_id == user.id)
        .where(DataSource.source_type == SourceType.URL)
    ).first()
    if pool is None:
        pool = DataSource(
            name="Library web pages", source_type=SourceType.URL, owner_id=user.id
        )
        db.add(pool)
        db.commit()
    entry = LibraryUrl(
        datasource_id=pool.id, url=url, crawl_depth=crawl_depth, max_pages=max_pages
    )
    db.add(entry)
    db.commit()
    return entry


def _linked_chatbot(db: Session, user: User, entries: list[LibraryUrl]) -> Chatbot:
    """A chatbot whose knowledge base selects the given web pages."""
    kb = KnowledgeBase(name="kb", user_id=user.id)
    db.add(kb)
    db.commit()
    chatbot = Chatbot(
        name="Histoire",
        owner_id=user.id,
        knowledge_base_id=kb.id,
        persona_type=ChatbotPersonaType.ASSISTANT.value,
        force_ocr=True,
    )
    db.add(chatbot)
    db.add(
        KnowledgeBaseDatasourceLink(
            knowledge_base_id=kb.id,
            datasource_id=entries[0].datasource_id,
            selection=SelectionService.serialize_selections(
                SelectionService.build_url_selections([e.id for e in entries])
            ),
        )
    )
    db.commit()
    return chatbot


class TestRefetchFromLibrary:
    """The library's refetch button updates the chatbots using the page."""

    def _refetch(
        self, db: Session, user: User, url_id: UUID, broker: AsyncMock
    ) -> LinkedChatbotsSync:
        handler = urls_routes.refetch_library_url.__wrapped__
        with patch.object(shared_broker, "publish", broker.publish):
            response: LinkedChatbotsSync = asyncio.run(
                handler(MagicMock(), url_id, db, user)
            )
            return response

    def test_linked_page_syncs_its_chatbots_instead_of_fetching(
        self, db: Session, test_user: User
    ) -> None:
        entry = _url_entry(db, test_user, "https://a.example.com/", 0, 1)
        chatbot = _linked_chatbot(db, test_user, [entry])
        broker = AsyncMock()
        reindex = AsyncMock(return_value=(True, None))

        with patch.object(IndexingService, "trigger_reindex_safe", reindex):
            response = self._refetch(db, test_user, entry.id, broker)

        assert [c.name for c in response.chatbots_syncing] == ["Histoire"]
        reindex.assert_awaited_once_with(
            session=db,
            knowledge_base_id=chatbot.knowledge_base_id,
            user=test_user,
            force=False,
            force_ocr=True,
        )
        # the chatbot sync fetches the page itself
        broker.publish.assert_not_awaited()

    def test_unlinked_page_is_only_fetched(self, db: Session, test_user: User) -> None:
        entry = _url_entry(db, test_user, "https://a.example.com/", 0, 1)
        broker = AsyncMock()

        response = self._refetch(db, test_user, entry.id, broker)

        assert response.chatbots_syncing == []
        message = json.loads(broker.publish.await_args.args[0])
        assert [e["url_id"] for e in message["urls"]] == [str(entry.id)]


class TestUpdateCrawlSettings:
    """Changing a page's depth and page cap refreshes the chatbots using it."""

    def _update(
        self, db: Session, user: User, url_id: UUID, body: LibraryUrlUpdate
    ) -> LinkedChatbotsSync:
        handler = urls_routes.update_library_url.__wrapped__
        with patch.object(shared_broker, "publish", AsyncMock().publish):
            response: LinkedChatbotsSync = asyncio.run(
                handler(MagicMock(), url_id, body, db, user)
            )
            return response

    def test_new_settings_are_saved_and_linked_chatbots_synced(
        self, db: Session, test_user: User
    ) -> None:
        entry = _url_entry(db, test_user, "https://a.example.com/", 0, 1)
        _linked_chatbot(db, test_user, [entry])
        reindex = AsyncMock(return_value=(True, None))

        with patch.object(IndexingService, "trigger_reindex_safe", reindex):
            response = self._update(
                db, test_user, entry.id, LibraryUrlUpdate(crawl_depth=2, max_pages=20)
            )

        assert [c.name for c in response.chatbots_syncing] == ["Histoire"]
        db.refresh(entry)
        assert (entry.crawl_depth, entry.max_pages) == (2, 20)

    def test_settings_over_a_chatbot_budget_are_refused(
        self, db: Session, test_user: User
    ) -> None:
        # 1 + 24 + 24 = 49 pages of the 50 a chatbot may use
        entry = _url_entry(db, test_user, "https://a.example.com/", 0, 1)
        crawls = [
            _url_entry(db, test_user, f"https://{name}.example.com/", 1, 24)
            for name in ("b", "c")
        ]
        _linked_chatbot(db, test_user, [entry, *crawls])
        reindex = AsyncMock(return_value=(True, None))

        with (
            patch.object(IndexingService, "trigger_reindex_safe", reindex),
            pytest.raises(HTTPException) as ei,
        ):
            self._update(
                db, test_user, entry.id, LibraryUrlUpdate(crawl_depth=1, max_pages=3)
            )

        assert ei.value.status_code == 400
        assert isinstance(ei.value.detail, dict)
        assert ei.value.detail["code"] == URL_CHATBOT_BUDGET_EXCEEDED
        assert ei.value.detail["chatbots"] == ["Histoire"]
        db.refresh(entry)
        assert (entry.crawl_depth, entry.max_pages) == (0, 1)
        reindex.assert_not_awaited()
