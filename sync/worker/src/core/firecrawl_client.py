"""Connector to the self-hosted Firecrawl server.

Firecrawl runs on its own server (services/firecrawl) so web pages are
fetched from an IP not shared with the Alice stacks. It renders the page,
strips navigation and footers (``onlyMainContent``) and returns markdown.

Two kinds of failure are kept apart:

- ``FirecrawlUnavailableError``: Firecrawl itself could not be reached or
  answered without a Firecrawl error body (network error, proxy 401/403,
  502). Retried with warnings, then raised; the caller must not blame the
  page for it.
- ``PageFetchError``: Firecrawl answered and the page is unusable. Carries
  a ``PageFailureReason`` so the teacher sees why (URL-T5).

Every request sends ``maxAge: 0`` so Firecrawl's cache never serves a stale
copy, and ``skipTlsVerification: false`` so a page behind a broken
certificate is refused instead of fetched unverified.
"""

from __future__ import annotations

import html
import logging
import time
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlparse

import requests

logger = logging.getLogger(__name__)

# per-page budget Firecrawl gets for rendering, in milliseconds
SCRAPE_TIMEOUT_MS = 60_000
# wait after page load before extracting, so content scripts add late (e.g.
# Wikipedia's archive links) is there on every fetch and the content hash
# does not flip between fetches of an unchanged page
SCRAPE_WAIT_MS = 3_000
# HTTP timeout of one call to Firecrawl, above the per-page budget
REQUEST_TIMEOUT_SECONDS = 90
RETRY_DELAY_SECONDS = 2.0
CRAWL_POLL_INTERVAL_SECONDS = 2.0
# user agent the fetched sites see, so they can identify Alice's requests.
# Firecrawl's browser engine applies it to the whole page context. robots.txt
# rules are still matched against Firecrawl's own agent names: a custom
# robots agent is an enterprise feature a self-hosted server refuses.
USER_AGENT = (
    "AliceBot/1.0 (compatible; Mozilla/5.0; Apache-HttpClient "
    "+https://alice.skilltech.tools)"
)

_SCRAPE_OPTIONS = {
    "formats": ["markdown"],
    "onlyMainContent": True,
    "maxAge": 0,
    "skipTlsVerification": False,
    "timeout": SCRAPE_TIMEOUT_MS,
    "waitFor": SCRAPE_WAIT_MS,
    "headers": {"User-Agent": USER_AGENT},
}


class PageFailureReason(StrEnum):
    """Why a web page could not be used. Values are the wire protocol.

    Mirrored by UrlPageFailureReason in api/app/models/enums.py.
    """

    # DNS, connection, TLS or timeout failure, or an unexpected HTTP status
    UNREACHABLE = "unreachable"
    # the server answered 404 or 410
    NOT_FOUND = "not_found"
    # the site refused automated access (403/429, anti-bot, robots.txt).
    # Firecrawl's browser engine reports a 401 the same way and does not
    # expose redirects, so most sign-in walls land here too
    BLOCKED = "blocked"
    # the site answered 401 or 407 with a readable status
    LOGIN_REQUIRED = "login_required"
    # the page loaded but no text could be extracted
    NOTHING_EXTRACTABLE = "nothing_extractable"
    # the address points at a file type Firecrawl does not convert
    UNSUPPORTED_CONTENT = "unsupported_content"
    # Firecrawl reported an error code not listed above
    FETCH_FAILED = "fetch_failed"
    # Firecrawl itself could not be reached; the page is not at fault
    FETCHER_UNAVAILABLE = "fetcher_unavailable"


_REASON_BY_FIRECRAWL_CODE = {
    "BAD_REQUEST": PageFailureReason.UNREACHABLE,
    "SCRAPE_DNS_RESOLUTION_ERROR": PageFailureReason.UNREACHABLE,
    "SCRAPE_SITE_ERROR": PageFailureReason.UNREACHABLE,
    "SCRAPE_SSL_ERROR": PageFailureReason.UNREACHABLE,
    "SCRAPE_TIMEOUT": PageFailureReason.UNREACHABLE,
    "SCRAPE_ALL_ENGINES_FAILED": PageFailureReason.BLOCKED,
    "SCRAPE_SITE_RESTRICTION_BLOCKED": PageFailureReason.BLOCKED,
    "SCRAPE_DOCUMENT_ANTIBOT_ERROR": PageFailureReason.BLOCKED,
    "SCRAPE_PDF_ANTIBOT_ERROR": PageFailureReason.BLOCKED,
    "SCRAPE_MEDIA_ACCESS_DENIED": PageFailureReason.BLOCKED,
    "SCRAPE_PDF_OCR_REQUIRED": PageFailureReason.NOTHING_EXTRACTABLE,
    "SCRAPE_UNSUPPORTED_FILE_ERROR": PageFailureReason.UNSUPPORTED_CONTENT,
}


class FirecrawlUnavailableError(Exception):
    """Firecrawl could not be reached or gave an answer we cannot read."""


class PageFetchError(Exception):
    """Firecrawl answered, and the page cannot be used."""

    def __init__(self, url: str, reason: PageFailureReason, detail: str):
        super().__init__(f"{reason.value} for {url!r}: {detail}")
        self.url = url
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class ScrapedPage:
    """One page as Firecrawl returned it."""

    source_url: str
    title: str
    markdown: str
    content_type: str


@dataclass(frozen=True)
class PageFailure:
    """One page of a crawl that could not be used."""

    url: str
    reason: PageFailureReason
    detail: str


@dataclass(frozen=True)
class CrawlResult:
    """Pages and failures of one crawl.

    ``timed_out`` is true when the crawl outlived its budget and was
    cancelled: the pages are the ones finished before that point.
    """

    pages: list[ScrapedPage]
    failures: list[PageFailure]
    timed_out: bool


class FirecrawlClient:
    """HTTP client for the Firecrawl v2 API behind the token-checking proxy."""

    def __init__(self, base_url: str, api_key: str, max_retries: int):
        if max_retries < 1:
            raise ValueError(f"max_retries must be at least 1, got {max_retries}")
        self.base_url = base_url.rstrip("/")
        self.max_retries = max_retries
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {api_key}"})

    def scrape(self, url: str) -> ScrapedPage:
        """Fetch one page as markdown. Raises PageFetchError or FirecrawlUnavailableError."""
        body = self._request("POST", "/v2/scrape", {"url": url, **_SCRAPE_OPTIONS})
        if body.get("success") is not True:
            raise _page_error_from_body(url, body)
        return _parse_page(url, _require_dict(body, "data", "/v2/scrape"))

    def crawl(
        self, url: str, max_depth: int, max_pages: int, budget_seconds: float
    ) -> CrawlResult:
        """Fetch a page and the same-site pages it links to, below its path.

        ``max_depth`` counts link hops from the start page; the sitemap is
        skipped so only linked pages are followed, and robots.txt is
        respected. Links that differ only by their query string count as one
        page, so views such as a wiki's ``?action=edit`` are not fetched as
        extra pages. A crawl that outlives ``budget_seconds`` is cancelled and
        returns the pages finished so far with ``timed_out`` set. Raises
        FirecrawlUnavailableError when the crawl cannot be started or fails
        as a whole.
        """
        started = self._request(
            "POST",
            "/v2/crawl",
            {
                "url": url,
                "limit": max_pages,
                "maxDiscoveryDepth": max_depth,
                "sitemap": "skip",
                "ignoreQueryParameters": True,
                "scrapeOptions": _SCRAPE_OPTIONS,
            },
        )
        if started.get("success") is not True:
            raise _page_error_from_body(url, started)
        crawl_id = _require_str(started, "id", "/v2/crawl")

        status_body, timed_out = self._wait_for_crawl(crawl_id, url, budget_seconds)
        documents = self._crawl_documents(crawl_id, status_body)
        errors = self._request("GET", f"/v2/crawl/{crawl_id}/errors", None)
        # cancelled after reading the results, so the scrapes it interrupts
        # are not reported as page failures
        if timed_out:
            self._cancel_crawl(crawl_id)

        pages: list[ScrapedPage] = []
        failures: list[PageFailure] = []
        for document in documents:
            page_url = _document_source_url(document, url)
            try:
                pages.append(_parse_page(page_url, document))
            except PageFetchError as e:
                failures.append(PageFailure(e.url, e.reason, e.detail))
        failures.extend(_parse_crawl_errors(errors))
        if timed_out:
            logger.warning(
                f"Crawl {crawl_id} of {url} exceeded {budget_seconds}s and was "
                f"cancelled, keeping {len(pages)} page(s) and "
                f"{len(failures)} failure(s) finished so far"
            )
        else:
            logger.info(
                f"Crawl {crawl_id} of {url}: {len(pages)} page(s), "
                f"{len(failures)} failure(s)"
            )
        return CrawlResult(pages=pages, failures=failures, timed_out=timed_out)

    def _wait_for_crawl(
        self, crawl_id: str, url: str, budget_seconds: float
    ) -> tuple[dict, bool]:
        """Poll until the crawl ends or its budget runs out.

        Returns the last status body and whether the budget ran out. A status
        check Firecrawl cannot answer is retried until the budget runs out,
        then raised: Firecrawl keeps its crawls across a restart, so one that
        is restarted mid-crawl resumes it and the poll picks it up again.
        """
        path = f"/v2/crawl/{crawl_id}"
        deadline = time.monotonic() + budget_seconds
        while True:
            try:
                status_body = self._request("GET", path, None)
            except FirecrawlUnavailableError as e:
                if time.monotonic() > deadline:
                    raise
                logger.warning(
                    f"Status of crawl {crawl_id} of {url} unavailable, polling "
                    f"again until its {budget_seconds:.0f}s budget runs out: {e}"
                )
                time.sleep(CRAWL_POLL_INTERVAL_SECONDS)
                continue
            status = status_body.get("status")
            if status == "completed":
                return status_body, False
            if status in ("failed", "cancelled"):
                raise FirecrawlUnavailableError(
                    f"Crawl {crawl_id} of {url!r} ended as {status}: "
                    f"{status_body.get('error')!r}"
                )
            if status != "scraping":
                raise FirecrawlUnavailableError(
                    f"Unexpected crawl status {status!r} for {crawl_id}: {status_body!r}"
                )
            if time.monotonic() > deadline:
                return status_body, True
            time.sleep(CRAWL_POLL_INTERVAL_SECONDS)

    def _crawl_documents(self, crawl_id: str, status_body: dict) -> list[dict]:
        """Return every scraped document of a crawl status, following ``next``.

        ``next`` is an absolute URL built from the Host header, so only its
        path and query are reused. A crawl that has not completed always
        has a ``next``, so paging stops at the first page without documents.
        """
        path = f"/v2/crawl/{crawl_id}"
        page_documents = _require_list(status_body, "data", path)
        documents = list(page_documents)
        next_url = status_body.get("next")
        while next_url and page_documents:
            parsed = urlparse(next_url)
            page_path = f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path
            page_body = self._request("GET", page_path, None)
            page_documents = _require_list(page_body, "data", page_path)
            documents.extend(page_documents)
            next_url = page_body.get("next")
        return documents

    def _cancel_crawl(self, crawl_id: str) -> None:
        try:
            self._request("DELETE", f"/v2/crawl/{crawl_id}", None)
        except FirecrawlUnavailableError as e:
            logger.warning(f"Could not cancel crawl {crawl_id}: {e}")

    def _request(self, method: str, path: str, payload: dict | None) -> dict:
        """Call Firecrawl, retrying transport failures with warnings.

        A JSON body with ``success: false`` is returned as-is: it is a
        verdict on the page, not a Firecrawl outage, so it is not retried.
        """
        url = f"{self.base_url}{path}"
        last_error = FirecrawlUnavailableError(f"{method} {path} was not attempted")
        for attempt in range(1, self.max_retries + 1):
            try:
                response = self.session.request(
                    method, url, json=payload, timeout=REQUEST_TIMEOUT_SECONDS
                )
            except requests.RequestException as e:
                last_error = FirecrawlUnavailableError(
                    f"{method} {path} failed: {e} (payload={payload!r})"
                )
            else:
                body = _json_body(response)
                if body is not None and (response.ok or body.get("success") is False):
                    return body
                last_error = FirecrawlUnavailableError(
                    f"{method} {path} answered {response.status_code}: "
                    f"{response.text[:500]!r} (payload={payload!r})"
                )
            if attempt < self.max_retries:
                logger.warning(
                    f"Firecrawl call failed (attempt {attempt}/{self.max_retries}), "
                    f"retrying: {last_error}"
                )
                time.sleep(RETRY_DELAY_SECONDS * attempt)
        raise last_error


def _json_body(response: requests.Response) -> dict | None:
    try:
        body = response.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _page_error_from_body(url: str, body: dict) -> PageFetchError:
    code = body.get("code")
    return PageFetchError(url, _reason_for_code(code), f"{code}: {body.get('error')}")


def _reason_for_code(code: object) -> PageFailureReason:
    if isinstance(code, str) and code in _REASON_BY_FIRECRAWL_CODE:
        return _REASON_BY_FIRECRAWL_CODE[code]
    return PageFailureReason.FETCH_FAILED


def _parse_page(source_url: str, document: dict) -> ScrapedPage:
    """Turn one Firecrawl document into a ScrapedPage, or raise PageFetchError.

    A successful answer can still describe an unusable page: Firecrawl
    returns 404s and error pages with their HTTP status in the metadata.
    """
    metadata = _require_dict(document, "metadata", "document")
    status = metadata.get("statusCode")
    if not isinstance(status, int):
        raise FirecrawlUnavailableError(
            f"Document for {source_url!r} has no integer statusCode: {metadata!r}"
        )
    reason = _reason_for_status(status)
    if reason is not None:
        raise PageFetchError(source_url, reason, f"HTTP {status}")

    markdown = document.get("markdown")
    if not isinstance(markdown, str) or not markdown.strip():
        raise PageFetchError(
            source_url,
            PageFailureReason.NOTHING_EXTRACTABLE,
            "no text extracted",
        )

    title = metadata.get("title")
    content_type = metadata.get("contentType")
    content_type = content_type if isinstance(content_type, str) else ""
    if content_type.startswith("application/pdf"):
        markdown = html.unescape(markdown)
    return ScrapedPage(
        source_url=source_url,
        title=title.strip() if isinstance(title, str) else "",
        markdown=markdown,
        content_type=content_type,
    )


def _reason_for_status(status: int) -> PageFailureReason | None:
    if status < 400:
        return None
    if status in (404, 410):
        return PageFailureReason.NOT_FOUND
    if status in (401, 407):
        return PageFailureReason.LOGIN_REQUIRED
    if status in (403, 429):
        return PageFailureReason.BLOCKED
    return PageFailureReason.UNREACHABLE


def _document_source_url(document: dict, fallback: str) -> str:
    metadata = document.get("metadata")
    if isinstance(metadata, dict):
        source = metadata.get("sourceURL") or metadata.get("url")
        if isinstance(source, str) and source:
            return source
    return fallback


def _parse_crawl_errors(body: dict) -> list[PageFailure]:
    failures: list[PageFailure] = []
    for entry in _require_list(body, "errors", "crawl errors"):
        if not isinstance(entry, dict) or not isinstance(entry.get("url"), str):
            raise FirecrawlUnavailableError(f"Malformed crawl error entry: {entry!r}")
        code = entry.get("code")
        failures.append(
            PageFailure(
                url=entry["url"],
                reason=_reason_for_code(code),
                detail=f"{code}: {entry.get('error')}",
            )
        )
    for blocked_url in _require_list(body, "robotsBlocked", "crawl errors"):
        failures.append(
            PageFailure(
                url=str(blocked_url),
                reason=PageFailureReason.BLOCKED,
                detail="disallowed by robots.txt",
            )
        )
    return failures


def _require_dict(body: dict, key: str, where: str) -> dict:
    value = body.get(key)
    if not isinstance(value, dict):
        raise FirecrawlUnavailableError(
            f"{where} response has no object {key!r}: {body!r}"
        )
    return value


def _require_list(body: dict, key: str, where: str) -> list:
    value = body.get(key)
    if not isinstance(value, list):
        raise FirecrawlUnavailableError(
            f"{where} response has no list {key!r}: {body!r}"
        )
    return value


def _require_str(body: dict, key: str, where: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value:
        raise FirecrawlUnavailableError(
            f"{where} response has no string {key!r}: {body!r}"
        )
    return value
