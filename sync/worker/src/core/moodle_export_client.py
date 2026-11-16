"""Moodle Content Export Python Client."""

import json
import logging
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse

import requests

from core.url_validation import (
    ValidatedUrl,
    make_pinned_session,
    validate_moodle_url,
)

logger = logging.getLogger(__name__)

DOWNLOAD_ATTEMPTS = 3
DOWNLOAD_RETRY_DELAY_SECONDS = 2.0
# a response this small may be a Moodle JSON error body instead of the file
ERROR_BODY_MAX_BYTES = 5000


class MoodleAuthenticationError(Exception):
    """Raised when Moodle rejects the supplied token."""


class MoodleConnectionError(Exception):
    """Raised for any Moodle API error other than authentication.

    Covers HTTP failures, non-JSON responses, and webservice errors that
    aren't `invalidtoken`. Catch MoodleAuthenticationError first to split
    auth from everything else.
    """


class MoodleAccessException(Exception):
    """Raised when Moodle returns errorcode=accessexception for a file.

    The token is valid for the webservice but may not download files,
    most often because 'Can download files' is off on the Content Export
    Service. It fails the whole course sync. Deliberately not a
    MoodleConnectionError so the worker reports it with error_kind 'auth',
    not 'connection'.
    """


class MoodleExportClient:
    """Moodle webservice/file client with SSRF-safe outbound HTTP.

    Hostname is validated and resolved once at construction; the resolved
    IP is pinned via make_pinned_session. File downloads that rewrite to
    the same host reuse the pin.
    """

    def __init__(
        self,
        moodle_url: str,
        token: str,
        timeout: int = 30,
        *,
        allow_private_networks: bool = False,
    ):
        self.moodle_url = moodle_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        # raises UrlValidationError on private/reserved IPs without an
        # allowlist match. allow_private_networks is the per-job capability
        # gate from the owner's role.
        self.validated: ValidatedUrl = validate_moodle_url(
            self.moodle_url, allow_private_networks=allow_private_networks
        )
        self.session = make_pinned_session(self.validated, verify=False)
        self.session.headers.update(
            {"User-Agent": "Moodle Content Export Python Client"}
        )

    def export_course(self, course_id: int) -> dict:
        return self._make_request(
            "local_contentexport_export_course", {"courseid": course_id}
        )

    def export_all_courses(
        self,
        include_hidden: bool = False,
        category_id: int = 0,
        offset: int = 0,
        limit: int = 50,
        include_non_enrolled: bool = False,
        include_site: bool = False,
    ) -> dict:
        return self._make_request(
            "local_contentexport_export_all_courses",
            {
                "include_hidden": include_hidden,
                "category_id": category_id,
                "offset": offset,
                "limit": limit,
                "include_non_enrolled": include_non_enrolled,
                "include_site": include_site,
            },
        )

    def download_file(
        self, file_url: str, destination: Path, show_progress: bool = False
    ) -> None:
        """Download a Moodle file to destination, or raise.

        Raises MoodleAccessException when Moodle refuses the download and
        MoodleConnectionError for any other failure: off-host URL, redirect,
        HTTP or network error (after retries), or a Moodle error body in
        place of the file. Nothing is left at destination on failure.
        """
        url_with_token = self._download_url(file_url)
        destination.parent.mkdir(parents=True, exist_ok=True)

        for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
            try:
                self._fetch_to(url_with_token, file_url, destination)
                break
            except requests.exceptions.RequestException as e:
                destination.unlink(missing_ok=True)
                # requests puts the full URL, token included, in its messages
                reason = self._redact(str(e))
                if attempt == DOWNLOAD_ATTEMPTS:
                    raise MoodleConnectionError(
                        f"Downloading {file_url} failed after {attempt} "
                        f"attempts: {reason}"
                    ) from None
                logger.warning(
                    "Download attempt %d/%d failed for %s: %s",
                    attempt,
                    DOWNLOAD_ATTEMPTS,
                    file_url,
                    reason,
                )
                time.sleep(DOWNLOAD_RETRY_DELAY_SECONDS)

        self._raise_for_error_body(file_url, destination)
        logger.info("Successfully downloaded file to %s", destination)

    def _download_url(self, file_url: str) -> str:
        """The file URL on the validated host, with the token appended."""
        # Moodle may return public URLs while connecting via an internal host;
        # rewrite pluginfile/webservice URLs to the configured moodle_url host.
        parsed = urlparse(file_url)
        if "/webservice/" in parsed.path or "/pluginfile.php" in parsed.path:
            moodle_parsed = urlparse(self.moodle_url)
            parsed = parsed._replace(
                scheme=moodle_parsed.scheme, netloc=moodle_parsed.netloc
            )

        # reject any URL whose host wasn't validated/pinned at __init__.
        # The pinned session falls back to normal DNS for off-host URLs,
        # which would reopen the SSRF window.
        if (parsed.hostname or "").lower() != self.validated.hostname.lower():
            raise MoodleConnectionError(
                f"Refusing to download {file_url} from non-validated host "
                f"{parsed.hostname} (expected {self.validated.hostname})"
            )

        query = parse_qsl(parsed.query, keep_blank_values=True)
        query.append(("token", self.token))
        return parsed._replace(query=urlencode(query)).geturl()

    def _fetch_to(self, url_with_token: str, file_url: str, destination: Path) -> None:
        # no redirects: a redirect would bypass the pinned host check
        # and could route to an unvalidated private IP. pluginfile.php
        # with a valid token returns bytes directly, so this is safe.
        response = self.session.get(
            url_with_token,
            timeout=self.timeout,
            stream=True,
            allow_redirects=False,
        )
        if response.is_redirect or response.is_permanent_redirect:
            raise MoodleConnectionError(
                f"Refusing to follow redirect for {file_url} -> "
                f"{self._redact(response.headers.get('Location', ''))}"
            )
        response.raise_for_status()

        with open(destination, "wb") as f:
            for chunk in response.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)

    def _raise_for_error_body(self, file_url: str, destination: Path) -> None:
        """Raise when the downloaded bytes are a Moodle JSON error, not the file."""
        if destination.stat().st_size >= ERROR_BODY_MAX_BYTES:
            return
        try:
            body = json.loads(destination.read_bytes())
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        if not (isinstance(body, dict) and "error" in body):
            return

        destination.unlink()
        errorcode = body.get("errorcode")
        # Moodle sends a generic message; the actual reason is in debuginfo
        detail = (
            f"{body['error']} (errorcode={errorcode}, "
            f"debuginfo={body.get('debuginfo')})"
        )
        if errorcode == "accessexception":
            raise MoodleAccessException(
                f"Moodle refused to download {file_url}: {detail}. Check that "
                "'Can download files' is enabled on the Content Export Service"
            )
        raise MoodleConnectionError(
            f"Moodle returned an error instead of {file_url}: {detail}"
        )

    def _redact(self, text: str) -> str:
        return text.replace(self.token, "REDACTED")

    def _make_request(self, function: str, params: dict) -> dict:
        url = f"{self.moodle_url}/webservice/rest/server.php"

        converted_params = {
            key: (1 if value is True else 0 if value is False else value)
            for key, value in params.items()
        }

        data = {
            "wstoken": self.token,
            "wsfunction": function,
            "moodlewsrestformat": "json",
            **converted_params,
        }

        try:
            response = self.session.post(
                url, data=data, timeout=self.timeout, allow_redirects=False
            )
            if response.is_redirect or response.is_permanent_redirect:
                raise MoodleConnectionError(
                    f"Refusing to follow redirect for {url} -> "
                    f"{response.headers.get('Location')}"
                )
            response.raise_for_status()
            result = response.json()
        except requests.exceptions.RequestException as e:
            raise MoodleConnectionError(f"Moodle request failed: {e}") from e
        except ValueError as e:
            raise MoodleConnectionError(
                f"Moodle returned non-JSON response: {e}"
            ) from e

        # Moodle encodes application errors as JSON 200s with an `errorcode`
        # field. `invalidtoken` is the auth signal; everything else is a
        # generic connection error so callers can split credential vs
        # operational failures with one except clause.
        if isinstance(result, dict) and "errorcode" in result:
            if result["errorcode"] == "invalidtoken":
                raise MoodleAuthenticationError(
                    f"Invalid Moodle token for domain: {self.moodle_url}"
                )
            message = result.get("message") or result.get("errorcode")
            raise MoodleConnectionError(f"Moodle API error: {message}")

        if isinstance(result, dict) and "error" in result:
            raise MoodleConnectionError(f"Moodle error: {result['error']}")

        return result
