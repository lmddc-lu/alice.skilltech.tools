"""URL source adapter.

A URL datasource is a user's pool of library web pages; each knowledge
base selects the entries its chatbot uses. An entry is a single page or a
crawl of the same-site pages below its address.

Fetching is the metadata sync of the pool: the API sends the entries to
fetch (``urls``), and ``sync_metadata`` fetches each one through the
self-hosted Firecrawl server, stores the markdown of every usable page
under the entry's prefix and returns one report per entry, which the API
stores as the entry's state and pages (``url_entries`` in the completion
message). Ingestion runs after that fetch and only reads what it stored:
``collect_files`` lists the pages from each selected entry's manifest.

Each entry owns its prefix, ``urls/{url_id}/``, holding one
``{file_id}.md`` per usable page and ``manifest.json``. An entry whose
fetch produced no usable page keeps its previous pages and manifest, so a
chatbot keeps answering from the last good copy. A page dropped from a
crawl leaves the manifest, and the ingestion's orphan sweep removes its
chunks from the index.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from minio.error import S3Error

from core.firecrawl_client import (
    FirecrawlClient,
    FirecrawlUnavailableError,
    PageFailure,
    PageFailureReason,
    PageFetchError,
    ScrapedPage,
)
from core.source_adapter import SourceAdapter
from core.source_types import SourceType
from core.storage_paths import get_library_url_path

logger = logging.getLogger(__name__)

MANIFEST_NAME = "manifest.json"
EXCERPT_CHARS = 500

_MD_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MD_HEADING = re.compile(r"(^|\n)\s*(#{1,6}\s+|[=-]{3,}\s*(?=\n|$))")
_MD_EMPHASIS = re.compile(r"[*_`\\]+")
_WHITESPACE = re.compile(r"\s+")


def crawl_budget_seconds(
    max_pages: int, seconds_per_page: float, min_seconds: float
) -> float:
    """Wall-clock budget of a crawl capped at ``max_pages``: it grows with the
    page cap and never drops below ``min_seconds``. Past it the crawl is
    cancelled and the pages finished so far are kept."""
    return max(min_seconds, max_pages * seconds_per_page)


def page_file_id(url_id: str, page_url: str) -> str:
    """Id the page's chunks carry in the index.

    Derived from the entry and the page address, so two entries reaching
    the same page in one knowledge base do not collide.
    """
    digest = hashlib.sha256(f"{url_id}\n{page_url}".encode()).hexdigest()
    return f"url-{digest[:16]}"


def markdown_excerpt(markdown: str) -> str:
    """Start of the page as plain text, for the preview shown before linking.

    Images are dropped and links keep only their text, so the preview reads
    like the page instead of like markdown.
    """
    text = _MD_IMAGE.sub("", markdown)
    text = _MD_LINK.sub(r"\1", text)
    text = _MD_HEADING.sub(" ", text)
    text = _MD_EMPHASIS.sub("", text)
    return _WHITESPACE.sub(" ", text).strip()[:EXCERPT_CHARS]


def url_display_name(url: str) -> str:
    """Scheme and trailing slash stripped, for pages without a title."""
    parsed = urlparse(url)
    name = f"{parsed.netloc}{parsed.path}".rstrip("/") or url
    return name[:80]


def page_display_name(title: str | None, url: str) -> str:
    """Name a page shows in progress and citations.

    The title alone is ambiguous when several pages of a site share it, so
    the address path follows it in parentheses.
    """
    if not title:
        return url_display_name(url)
    parsed = urlparse(url)
    path = parsed.path.rstrip("/") or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    return f"{title} ({path})"


class FirecrawlNotConfiguredError(Exception):
    """A fetch reached a worker started without FIRECRAWL_URL and
    FIRECRAWL_API_KEY, i.e. a deployment without web pages."""


class UrlSourceAdapter(SourceAdapter):
    source_type = SourceType.URL

    def __init__(self, config, storage):
        self.config = config
        self.storage = storage
        # None without Firecrawl settings: stored pages are still listed for
        # ingestion, fetching raises
        self.firecrawl: FirecrawlClient | None = (
            FirecrawlClient(
                config.firecrawl_url, config.firecrawl_api_key, config.max_retries
            )
            if config.firecrawl_url is not None
            else None
        )

    def sync_metadata(self, message: dict, force: bool) -> list[dict]:
        """Fetch every entry of the message and return one report per entry.

        Never raises for a page or for Firecrawl being down: those become
        the entry's failure reason, so the other entries still get fetched.
        Raises FirecrawlNotConfiguredError on a worker without Firecrawl
        settings; the failed job then marks every entry failed.
        """
        datasource_id = str(message["datasource_id"])
        owner_id = str(message["owner_id"])
        firecrawl = self.firecrawl
        if firecrawl is None:
            raise FirecrawlNotConfiguredError(
                f"Cannot fetch {len(message['urls'])} web page(s) of datasource "
                f"{datasource_id}: FIRECRAWL_URL and FIRECRAWL_API_KEY are not "
                "set on this worker"
            )
        reports = [
            self._fetch_entry(firecrawl, owner_id, datasource_id, entry)
            for entry in message["urls"]
        ]
        logger.info(
            f"URL datasource {datasource_id}: fetched {len(reports)} entr(y/ies)"
        )
        return reports

    def collect_files(self, datasource: dict, owner_id: str) -> list[dict]:
        """One ingestion entry per stored page of the selected entries.

        The page's content hash rides along as content_etag, so the
        incremental sync skips a page whose text did not move and replaces
        the chunks of one that did. An entry never fetched successfully
        has no manifest and contributes nothing; its failure is already on
        the entry in the library.
        """
        datasource_id = str(datasource["datasource_id"])
        ds_owner_id = str(datasource.get("owner_id", owner_id))

        objects: list[dict] = []
        for selection in datasource.get("selected_files", []):
            url_id = str(selection["url_id"])
            prefix = get_library_url_path(ds_owner_id, datasource_id, url_id)
            manifest = self._load_manifest(prefix)
            if manifest is None:
                logger.warning(
                    f"No stored pages for library URL {url_id} "
                    f"({selection.get('url')!r}), skipping it"
                )
                continue
            for page in manifest["pages"]:
                objects.append(
                    {
                        "path": Path(f"{prefix}/{page['basename']}"),
                        "file_id": page["file_id"],
                        "filename": page_display_name(page["title"], page["url"]),
                        "mime_type": "text/markdown",
                        "source_url": page["url"],
                        "content_etag": page["content_hash"],
                    }
                )
        logger.info(
            f"Collected {len(objects)} web page(s) of datasource {datasource_id}"
        )
        return objects

    def _fetch_entry(
        self, firecrawl: FirecrawlClient, owner_id: str, datasource_id: str, entry: dict
    ) -> dict:
        url_id = str(entry["url_id"])
        url = str(entry["url"])
        crawl_depth = int(entry["crawl_depth"])
        max_pages = int(entry["max_pages"])
        budget_seconds = crawl_budget_seconds(
            max_pages,
            self.config.url_crawl_seconds_per_page,
            self.config.url_crawl_min_budget_seconds,
        )
        fetched_at = datetime.now(UTC).isoformat()

        try:
            if crawl_depth == 0:
                pages, failures, timed_out = [firecrawl.scrape(url)], [], False
            else:
                result = firecrawl.crawl(url, crawl_depth, max_pages, budget_seconds)
                pages, failures, timed_out = (
                    result.pages,
                    result.failures,
                    result.timed_out,
                )
        except PageFetchError as e:
            logger.warning(f"Fetch of {url!r} failed: {e}")
            return _failed_entry(url_id, fetched_at, e.reason, e.detail)
        except FirecrawlUnavailableError as e:
            logger.error(f"Firecrawl unavailable while fetching {url!r}: {e}")
            return _failed_entry(
                url_id, fetched_at, PageFailureReason.FETCHER_UNAVAILABLE, str(e)
            )

        if not pages:
            start_failure = next((f for f in failures if f.url == url), None)
            if start_failure is not None:
                return _failed_entry(
                    url_id, fetched_at, start_failure.reason, start_failure.detail
                )
            if timed_out:
                return _failed_entry(
                    url_id,
                    fetched_at,
                    PageFailureReason.UNREACHABLE,
                    f"the crawl exceeded {budget_seconds:.0f}s "
                    "before any page was fetched",
                )
            return _failed_entry(
                url_id,
                fetched_at,
                PageFailureReason.NOTHING_EXTRACTABLE,
                f"the crawl reached {len(failures)} page(s), none usable",
            )

        prefix = get_library_url_path(owner_id, datasource_id, url_id)
        stored = self._store_pages(prefix, url_id, pages)
        # keyed by address: a crawl can report a page twice (a scraped copy
        # and an error, or two errors)
        page_reports: dict[str, dict] = {}
        for page in pages:
            page_reports.setdefault(page.source_url, _page_report(page, stored))
        for failure in failures:
            page_reports.setdefault(failure.url, _failed_page_report(url_id, failure))
        start_title = next((p.title for p in pages if p.source_url == url), None)
        return {
            "url_id": url_id,
            "fetched_at": fetched_at,
            "failure_reason": None,
            "failure_detail": None,
            "title": start_title or pages[0].title or None,
            "pages": list(page_reports.values()),
        }

    def _store_pages(
        self, prefix: str, url_id: str, pages: list[ScrapedPage]
    ) -> dict[str, dict]:
        """Write the pages and the manifest, drop pages no longer present.

        Returns the manifest entries keyed by page address. An unchanged
        page whose object is still there is not uploaded again.
        """
        previous = self._load_manifest(prefix)
        previous_by_url = (
            {page["url"]: page for page in previous["pages"]} if previous else {}
        )

        stored: dict[str, dict] = {}
        for page in pages:
            if page.source_url in stored:
                continue
            file_id = page_file_id(url_id, page.source_url)
            content_hash = hashlib.sha256(page.markdown.encode("utf-8")).hexdigest()
            manifest_page = {
                "url": page.source_url,
                "file_id": file_id,
                "basename": f"{file_id}.md",
                "title": page.title,
                "content_hash": content_hash,
            }
            object_name = f"{prefix}/{manifest_page['basename']}"
            old = previous_by_url.get(page.source_url)
            unchanged = old is not None and old["content_hash"] == content_hash
            if not (unchanged and self._object_exists(object_name)):
                self._upload_bytes(object_name, page.markdown.encode("utf-8"))
            stored[page.source_url] = manifest_page

        for old_url, old_page in previous_by_url.items():
            if old_url not in stored:
                self._remove_object(f"{prefix}/{old_page['basename']}")

        self._upload_bytes(
            f"{prefix}/{MANIFEST_NAME}",
            json.dumps({"pages": list(stored.values())}, indent=2).encode("utf-8"),
        )
        return stored

    def _load_manifest(self, prefix: str) -> dict | None:
        """The entry's manifest, or None when the entry was never stored."""
        object_name = f"{prefix}/{MANIFEST_NAME}"
        if not self._object_exists(object_name):
            return None
        with tempfile.TemporaryDirectory() as temp_dir:
            local_path = Path(temp_dir) / MANIFEST_NAME
            self.storage.download_file(self.config.bucket_name, object_name, local_path)
            manifest = json.loads(local_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or not isinstance(
            manifest.get("pages"), list
        ):
            raise ValueError(f"Malformed URL manifest at {object_name}: {manifest!r}")
        return manifest

    def _upload_bytes(self, object_name: str, content: bytes) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            local_path = Path(temp_dir) / Path(object_name).name
            local_path.write_bytes(content)
            self.storage._upload_with_retry(
                self.config.bucket_name, object_name, local_path
            )

    def _remove_object(self, object_name: str) -> None:
        self.storage.client.remove_object(
            bucket_name=self.config.bucket_name, object_name=object_name
        )

    def _object_exists(self, object_name: str) -> bool:
        try:
            self.storage.client.stat_object(
                bucket_name=self.config.bucket_name, object_name=object_name
            )
            return True
        except S3Error as e:
            if e.code == "NoSuchKey":
                return False
            raise


def _failed_entry(
    url_id: str, fetched_at: str, reason: PageFailureReason, detail: str
) -> dict:
    return {
        "url_id": url_id,
        "fetched_at": fetched_at,
        "failure_reason": reason.value,
        "failure_detail": detail,
        "title": None,
        "pages": None,
    }


def _page_report(page: ScrapedPage, stored: dict[str, dict]) -> dict:
    manifest_page = stored[page.source_url]
    return {
        "url": page.source_url,
        "file_id": manifest_page["file_id"],
        "title": page.title or None,
        "failure_reason": None,
        "failure_detail": None,
        "content_type": page.content_type or None,
        "char_count": len(page.markdown),
        "excerpt": markdown_excerpt(page.markdown),
        "content_hash": manifest_page["content_hash"],
    }


def _failed_page_report(url_id: str, failure: PageFailure) -> dict:
    return {
        "url": failure.url,
        "file_id": page_file_id(url_id, failure.url),
        "title": None,
        "failure_reason": failure.reason.value,
        "failure_detail": failure.detail,
        "content_type": None,
        "char_count": 0,
        "excerpt": None,
        "content_hash": None,
    }
