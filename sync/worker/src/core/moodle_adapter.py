"""Moodle source adapter.

Metadata sync, content download, missing-file detection, HTML
sanitization, and storage-path layout for Moodle course files. Takes
config and storage so tests can drive it directly with stubs.
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import re
import tempfile
from pathlib import Path
from typing import Literal, TypedDict
from urllib.parse import unquote

from bs4 import BeautifulSoup
from minio.datatypes import Object
from minio.error import S3Error

from core.moodle_export_client import (
    MoodleAccessException,
    MoodleAuthenticationError,
    MoodleConnectionError,
    MoodleExportClient,
)
from core.source_adapter import (
    CourseResult,
    CourseSyncOutcome,
    PrunedFile,
    SourceAdapter,
    attach_course_results,
    course_error_text,
)
from core.source_types import SourceType
from core.storage_paths import get_connection_path
from core.url_validation import UrlValidationError
from storage.minio_client import StorageListingError, object_etag

logger = logging.getLogger(__name__)


class MissingCourseCacheError(Exception):
    """A course selected for export has no course manifest in the cache."""


class ExportCourseRef(TypedDict):
    """The course fields of an export message that locate its cache."""

    datasource_id: str
    owner_id: str
    moodle_domain: str
    course_id: str


class ExportObject(TypedDict):
    """One cached object of a course, as an export lists it."""

    key: str
    # the course manifest filename (``Biology > Lab 2 > a.pdf``), or the
    # object basename when the manifest does not know it
    filename: str
    size: int
    # section, activity or glossary text, as opposed to a Moodle file
    is_text: bool


class InvalidCourseManifestError(Exception):
    """text_content_manifest.json exists but is not a JSON object.

    Raised instead of ingesting without the manifest: without it stale
    objects are re-ingested unenriched and pruned records lose their file_id.
    """


# what the reconcile check decided for one course
CourseCheck = Literal["absent", "current", "reconcile"]

MANIFEST_NAME = "text_content_manifest.json"

# course subfolder holding the HTML generated from sections, activities and
# glossary entries
TEXT_CONTENT_DIR = "text_content"


def _course_file_relative_path(
    section_num: int, activity_id: str, file_id: str, filename: str
) -> str:
    """Path of a Moodle file inside its course folder.

    The section is part of the path, so when an activity moves to another
    section the same file gets a new path while keeping its basename.
    """
    return f"section_{section_num}/activity_{activity_id}/file_{file_id}_{filename}"


def _expected_course_paths(course: dict, text_storage_filenames: list[str]) -> set[str]:
    """Course-relative paths of every object the export says the course holds:
    each activity file at its current section, and each generated text item."""
    paths = {f"{TEXT_CONTENT_DIR}/{name}" for name in text_storage_filenames}
    for section in course.get("sections", []):
        section_num = section.get("section_number", 0)
        for activity in section.get("activities", []):
            for file_info in activity.get("files", []):
                paths.add(
                    _course_file_relative_path(
                        section_num,
                        str(activity["id"]),
                        str(file_info["id"]),
                        file_info["filename"],
                    )
                )
    return paths


def selected_course_ids(selected_files: list[str]) -> list[str]:
    """Course ids of the `course:<id>` selections, in selection order."""
    return [s.split(":")[1] for s in selected_files if s.startswith("course:")]


def failed_course_results(
    datasource_id: str, selected_files: list[str], error: BaseException
) -> list[CourseResult]:
    """A failed result for every selected course, for a failure that happened
    before any course was tried (the Moodle connection check)."""
    return [
        {
            "datasource_id": datasource_id,
            "course_id": course_id,
            "outcome": CourseSyncOutcome.FAILED,
            "error": course_error_text(error),
        }
        for course_id in selected_course_ids(selected_files)
    ]


def _unescape_activity(activity: dict) -> dict:
    unescaped = dict(activity)
    if "name" in activity:
        unescaped["name"] = html.unescape(activity["name"])
    content_data = activity.get("content_data")
    if isinstance(content_data, dict) and content_data.get("type") == "glossary":
        unescaped["content_data"] = {
            **content_data,
            "entries": [
                {**entry, "concept": html.unescape(entry.get("concept") or "")}
                for entry in content_data.get("entries") or []
            ],
        }
    return unescaped


def unescape_course_names(course: dict) -> dict:
    """A copy of an exported course with its display names unescaped.

    The Moodle export sends course, section, activity and glossary entry
    names HTML-escaped ("H&amp;M"). They are plain text in Alice (cache file
    names, citations, course names), so they are unescaped once here, where a
    course enters the adapter. HTML fields (summaries, descriptions, content)
    and file names are left as sent.
    """
    unescaped = dict(course)
    for key in ("fullname", "shortname"):
        if key in course:
            unescaped[key] = html.unescape(course[key])
    if "sections" in course:
        unescaped["sections"] = [
            _unescape_section(section) for section in course["sections"]
        ]
    return unescaped


def _unescape_section(section: dict) -> dict:
    unescaped = dict(section)
    if "name" in section:
        unescaped["name"] = html.unescape(section["name"])
    if "activities" in section:
        unescaped["activities"] = [
            _unescape_activity(activity) for activity in section["activities"]
        ]
    return unescaped


def _course_result(
    datasource_id: str, course_id: str, outcome: str, error: BaseException | None
) -> CourseResult:
    return {
        "datasource_id": datasource_id,
        "course_id": course_id,
        "outcome": outcome,
        "error": course_error_text(error) if error is not None else None,
    }


def _hash_file(path: Path) -> str:
    """SHA-1 hex digest of a file's content.

    Matches the algorithm of Moodle's contenthash so text-content hashes and
    file hashes in the manifest read consistently.
    """
    digest = hashlib.sha1()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


class MoodleSourceAdapter(SourceAdapter):
    """Strategy for the MOODLE source type."""

    source_type = SourceType.MOODLE

    def __init__(self, config, storage):
        self.config = config
        self.storage = storage

    def build_client(
        self,
        moodle_domain: str,
        moodle_token: str,
        *,
        allow_private_networks: bool = False,
    ) -> MoodleExportClient:
        """Build a MoodleExportClient, mapping SSRF rejection to a typed error.

        validate_moodle_url raises UrlValidationError when the URL is
        rejected; surfaced as MoodleConnectionError so the job-error path
        doesn't reclassify it as an auth failure.
        """
        try:
            return MoodleExportClient(
                moodle_domain,
                moodle_token,
                timeout=self.config.moodle_request_timeout,
                allow_private_networks=allow_private_networks,
            )
        except UrlValidationError as e:
            raise MoodleConnectionError(f"Moodle URL rejected by SSRF allowlist: {e}")

    def test_connection(
        self,
        moodle_domain: str,
        moodle_token: str,
        *,
        allow_private_networks: bool = False,
    ) -> None:
        """Smoke-test the Moodle webservice.

        MoodleExportClient already raises typed errors for invalidtoken
        and generic webservice failures; this just guards against an
        unexpectedly empty response shape.
        """
        client = self.build_client(
            moodle_domain, moodle_token, allow_private_networks=allow_private_networks
        )
        response = client.export_all_courses(limit=1)
        if not response or not isinstance(response, dict):
            raise MoodleConnectionError(f"Invalid response from Moodle API: {response}")
        total_courses = response.get("pagination", {}).get("total_courses", 0)
        logger.info(
            f"Connected to Moodle successfully. Found {total_courses} total courses"
        )

    def sync_metadata(self, message: dict, force: bool) -> list[dict]:
        """Page through the Moodle export and return formatted course metadata."""
        moodle_domain = message.get("moodle_domain")
        moodle_token = message.get("moodle_token")
        allow_private = message.get("owner_role") == "admin"

        if not moodle_domain or not moodle_token:
            raise ValueError("Moodle domain and token are required")

        logger.info(f"Starting Moodle metadata sync for domain: {moodle_domain}")
        self.test_connection(
            moodle_domain, moodle_token, allow_private_networks=allow_private
        )
        client = self.build_client(
            moodle_domain, moodle_token, allow_private_networks=allow_private
        )

        all_courses: list[dict] = []
        offset = 0
        limit = 50

        while True:
            response = client.export_all_courses(
                include_hidden=True,
                include_non_enrolled=True,
                include_site=True,
                offset=offset,
                limit=limit,
            )
            courses = response.get("courses", [])
            all_courses.extend(unescape_course_names(course) for course in courses)
            pagination = response.get("pagination", {})
            if not pagination.get("has_more", False):
                break
            offset = pagination.get("next_offset", offset + limit)
            logger.info(f"Fetched {len(all_courses)} courses so far...")

        logger.info(f"Successfully retrieved {len(all_courses)} courses from Moodle")

        formatted_courses: list[dict] = []
        for course in all_courses:
            try:
                formatted_courses.append(self._format_course_metadata(course))
            except Exception as e:
                logger.warning(
                    f"Error formatting course {course.get('id', 'unknown')}: {e}"
                )

        return formatted_courses

    def _format_course_metadata(self, course: dict) -> dict:
        course_id = str(course["id"])
        structure = self._extract_course_structure(course)
        total_sections = len(course.get("sections", []))
        total_activities = sum(
            len(section.get("activities", [])) for section in course.get("sections", [])
        )
        total_files = sum(
            len(activity.get("files", []))
            for section in course.get("sections", [])
            for activity in section.get("activities", [])
        )
        version_hash = self._create_course_version_hash(course)

        return {
            "id": course_id,
            "fullname": course["fullname"],
            "shortname": course.get("shortname", ""),
            "category": course.get("category", "Uncategorized"),
            "description": course.get("description", ""),
            "format": course.get("format", ""),
            "version_hash": version_hash,
            "structure": structure,
            "total_sections": total_sections,
            "total_activities": total_activities,
            "total_files": total_files,
            "selection_key": f"course:{course_id}",
        }

    def _extract_course_structure(self, course: dict) -> dict:
        course_id = str(course["id"])
        structure: dict = {
            "_course_selection_key": f"course:{course_id}",
            "_course_info": {"id": course_id, "total_files": 0, "total_activities": 0},
        }

        for section in course.get("sections", []):
            section_name = section.get(
                "name", f"Section {section.get('section_number', '')}"
            )
            section_info: dict = {
                "id": section.get("id"),
                "section_number": section.get("section_number", 0),
                "summary": section.get("summary", ""),
                "section_url": section.get("section_url", ""),
                "activities": {},
            }

            for activity in section.get("activities", []):
                activity_name = activity.get("name", "Unnamed Activity")
                activity_id = str(activity["id"])
                activity_info: dict = {
                    "type": activity.get("type", "unknown"),
                    "id": activity_id,
                    "description": activity.get("description", ""),
                    "files": [],
                }

                # expose glossary entries (id + concept) so the API can offer
                # per-entry browsing; definitions live in the indexed documents
                content_data = activity.get("content_data")
                if (
                    isinstance(content_data, dict)
                    and content_data.get("type") == "glossary"
                ):
                    activity_info["entries"] = [
                        {
                            "id": str(entry.get("id", "")),
                            "concept": entry.get("concept", ""),
                        }
                        for entry in content_data.get("entries") or []
                    ]

                for file_info in activity.get("files", []):
                    file_id = str(file_info.get("id"))
                    file_data = {
                        "id": file_id,
                        "filename": file_info.get("filename", ""),
                        "filepath": file_info.get("filepath", ""),
                        "filesize": file_info.get("filesize", 0),
                        "mimetype": file_info.get("mimetype", ""),
                        "download_url": file_info.get("download_url", ""),
                        "selection_key": f"{activity_id}:{file_id}",
                    }
                    activity_info["files"].append(file_data)
                    structure["_course_info"]["total_files"] += 1

                section_info["activities"][activity_name] = activity_info
                structure["_course_info"]["total_activities"] += 1

            structure[section_name] = section_info

        return structure

    def _create_course_version_hash(self, course: dict) -> str:
        structure_data = {
            "id": course["id"],
            "sections": [
                {
                    "id": s["id"],
                    "name": s["name"],
                    "section_number": s.get("section_number", 0),
                    "activities": [
                        {
                            "id": a["id"],
                            "name": a["name"],
                            "type": a.get("type", "unknown"),
                            "files": [
                                {
                                    "id": f.get("id"),
                                    "filename": f.get("filename"),
                                    "filesize": f.get("filesize"),
                                    "hash": f.get("hash", ""),
                                }
                                for f in a.get("files", [])
                            ],
                        }
                        for a in s.get("activities", [])
                    ],
                }
                for s in course.get("sections", [])
            ],
        }
        return hashlib.md5(
            json.dumps(structure_data, sort_keys=True).encode()
        ).hexdigest()

    def sync_content(
        self, message: dict, selected_files: list, force: bool
    ) -> tuple[int, list[CourseResult]]:
        """Download selected Moodle files to S3.

        selected_files contains `course:<id>` keys. Every course is tried;
        when any failed, the first failure is re-raised after the last
        course with the course results attached.
        """
        moodle_domain = message.get("moodle_domain")
        moodle_token = message.get("moodle_token")
        datasource_id = message["datasource_id"]
        owner_id = message["owner_id"]
        allow_private = message.get("owner_role") == "admin"

        if not moodle_domain or not moodle_token:
            raise ValueError("Moodle domain and token are required")

        logger.info(f"Starting Moodle content sync for domain: {moodle_domain}")
        logger.info(
            f"Owner id: {owner_id}, Selections to process: {len(selected_files)}"
        )

        self.test_connection(
            moodle_domain, moodle_token, allow_private_networks=allow_private
        )
        client = self.build_client(
            moodle_domain, moodle_token, allow_private_networks=allow_private
        )

        course_ids = selected_course_ids(selected_files)
        ignored = [s for s in selected_files if not s.startswith("course:")]
        if ignored:
            logger.warning(
                f"Ignoring {len(ignored)} non-course selection(s); "
                f"individual-file selection is not supported: {ignored}"
            )
        logger.info(f"Processing {len(course_ids)} courses")

        files_downloaded = 0
        results: list[CourseResult] = []
        first_error: Exception | None = None
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_dir_path = Path(temp_dir)

            for course_id in course_ids:
                # index pruning is wired through ensure_content (which has the
                # vector-store client); sync_content only refreshes storage
                try:
                    download = self._download_entire_course(
                        client,
                        course_id,
                        temp_dir_path,
                        datasource_id,
                        owner_id,
                        moodle_domain,
                    )
                except Exception as e:
                    logger.error(f"Content sync of course {course_id} failed: {e}")
                    results.append(
                        _course_result(
                            datasource_id, course_id, CourseSyncOutcome.FAILED, e
                        )
                    )
                    first_error = first_error or e
                    continue
                if download is None:
                    results.append(
                        _course_result(
                            datasource_id, course_id, CourseSyncOutcome.ABSENT, None
                        )
                    )
                    continue
                downloaded, _ = download
                files_downloaded += downloaded
                results.append(
                    _course_result(
                        datasource_id, course_id, CourseSyncOutcome.DOWNLOADED, None
                    )
                )
                logger.info(f"Downloaded {downloaded} files from course {course_id}")

        if first_error is not None:
            attach_course_results(first_error, results)
            raise first_error

        logger.info(
            f"Content sync completed. Total files downloaded: {files_downloaded}"
        )
        return files_downloaded, results

    def sanitize_html(self, html: str, files: list[dict] | None = None) -> str:
        """Clean Moodle HTML for RAG ingestion.

        When files (an activity's files[] array) is provided,
        `@@PLUGINFILE@@/<name>` references in <img>/<a> are rewritten to
        the matching file's download_url, and <div class="h5p-placeholder">
        elements are replaced with a marker pointing at the companion H5P
        document (ingested separately). Unresolved references are stripped.
        """
        if not html:
            return ""
        html = html.replace("\r\n", "\n")
        soup = BeautifulSoup(html, "html.parser")

        file_map: dict[str, str] = {}
        for f in files or []:
            name = f.get("filename")
            url = f.get("download_url")
            if name and url:
                file_map[unquote(name)] = url

        pluginfile_re = re.compile(r"@@PLUGINFILE@@/([^\s\"'<>]+)")

        def resolve(reference: str) -> str | None:
            match = pluginfile_re.search(reference)
            if not match:
                return None
            return file_map.get(unquote(match.group(1)))

        for tag in soup.find_all(["iframe", "script", "style"]):
            tag.decompose()

        # resolve H5P placeholders before the @@PLUGINFILE@@ strip below
        # erases the filename. The .h5p name lives in data-h5p-file or as
        # @@PLUGINFILE@@/<name> in the div text.
        for div in soup.find_all("div", class_="h5p-placeholder"):
            h5p_name = div.get("data-h5p-file")
            if not h5p_name:
                match = pluginfile_re.search(div.get_text())
                if match:
                    h5p_name = unquote(match.group(1))
            if h5p_name:
                marker = soup.new_tag("p")
                em = soup.new_tag("em")
                em.string = (
                    f"Embedded H5P content: {h5p_name} "
                    f"(indexed as a separate document)."
                )
                marker.append(em)
                div.replace_with(marker)
            else:
                div.decompose()

        for img in soup.find_all("img"):
            src = img.get("src", "")
            # src is a single-valued attribute, bs4 returns it as a string
            if not isinstance(src, str) or "@@PLUGINFILE@@" not in src:
                continue
            resolved = resolve(src)
            if resolved:
                img["src"] = resolved
            else:
                img.decompose()

        for anchor in soup.find_all("a"):
            href = anchor.get("href", "")
            # href is a single-valued attribute, bs4 returns it as a string
            if not isinstance(href, str) or "@@PLUGINFILE@@" not in href:
                continue
            resolved = resolve(href)
            if resolved:
                anchor["href"] = resolved

        # strip remaining @@PLUGINFILE@@ text fragments (unresolved refs)
        for element in soup.find_all(string=re.compile(r"@@PLUGINFILE@@")):
            element.replace_with(re.sub(r"@@PLUGINFILE@@\S*", "", str(element)))

        # unwrap single-cell layout tables
        for table in soup.find_all("table"):
            cells = table.find_all("td")
            if len(cells) <= 2:
                table.replace_with(*[c for cell in cells for c in cell.children])

        return str(soup)

    def extract_text_content(
        self,
        course: dict,
        temp_dir: Path,
        datasource_id: str,
        owner_id: str,
        moodle_domain: str,
    ) -> list[dict]:
        """Extract section/activity text content as HTML files.

        Returns dicts with: local_path, storage_filename, filename,
        source_url, mime_type, file_id.
        """
        course_name = course.get("fullname", "Unknown Course")
        course_id = str(course["id"])
        results: list[dict] = []

        for section in course.get("sections", []):
            section_id = str(section.get("id", ""))
            section_name = section.get(
                "name", f"Section {section.get('section_number', '')}"
            )
            summary = section.get("summary", "")

            plain_text = BeautifulSoup(summary, "html.parser").get_text(strip=True)
            if len(plain_text) >= 50:
                sanitized = self.sanitize_html(summary)
                html_content = (
                    f"<h1>{html.escape(course_name)} &gt; "
                    f"{html.escape(section_name)}</h1>\n{sanitized}"
                )
                filename = f"moodle_section_{section_id}.html"
                file_path = temp_dir / filename

                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(html_content)

                results.append(
                    {
                        "local_path": file_path,
                        "storage_filename": filename,
                        "filename": f"{course_name} > {section_name}",
                        "source_url": section.get("section_url", ""),
                        "mime_type": "text/html",
                        "file_id": f"moodle_section_{course_id}_{section_id}",
                    }
                )

            for activity in section.get("activities", []):
                activity_id = str(activity.get("id", ""))
                activity_name = activity.get("name", "Unnamed Activity")
                content_data = activity.get("content_data", {})

                # glossaries carry term/definition pairs in content_data.entries
                # rather than a content body; emit one document per entry so each
                # concept embeds as its own vector instead of the whole glossary
                # collapsing into a single merged chunk.
                if (
                    isinstance(content_data, dict)
                    and content_data.get("type") == "glossary"
                ):
                    results.extend(
                        self._extract_glossary_entries(course, activity, temp_dir)
                    )
                    continue

                # merge content_data.content and description so the sanitizer
                # can resolve @@PLUGINFILE@@ refs from either side (mod_page
                # often splits body and embedded image across the two). Skip
                # description when it duplicates content verbatim.
                content_text = ""
                if isinstance(content_data, dict):
                    content_text = content_data.get("content", "") or ""
                description = activity.get("description", "") or ""
                parts: list[str] = []
                if content_text:
                    parts.append(content_text)
                if description and description.strip() != content_text.strip():
                    parts.append(description)
                content = "\n".join(parts)

                plain_text = BeautifulSoup(content, "html.parser").get_text(strip=True)
                if len(plain_text) < 50:
                    continue

                sanitized = self.sanitize_html(
                    content, files=activity.get("files") or []
                )
                html_content = (
                    f"<h1>{html.escape(course_name)} &gt; "
                    f"{html.escape(activity_name)}</h1>\n{sanitized}"
                )
                act_filename = f"moodle_activity_{activity_id}.html"
                act_path = temp_dir / act_filename

                with open(act_path, "w", encoding="utf-8") as f:
                    f.write(html_content)

                results.append(
                    {
                        "local_path": act_path,
                        "storage_filename": act_filename,
                        "filename": f"{course_name} > {activity_name}",
                        "source_url": activity.get("activity_url", ""),
                        "mime_type": "text/html",
                        "file_id": f"moodle_activity_{course_id}_{activity_id}",
                    }
                )

        logger.info(
            f"Extracted {len(results)} text content items from course {course_name}"
        )
        return results

    def _extract_glossary_entries(
        self, course: dict, activity: dict, temp_dir: Path
    ) -> list[dict]:
        """Emit one HTML document per glossary entry.

        Each entry (concept + definition) becomes its own document so it
        embeds as a self-contained vector rather than the whole glossary
        collapsing into a single chunk. Entries are always emitted, with no
        minimum-length threshold, since a short term/definition pair is still
        a useful retrieval unit.
        """
        course_name = course.get("fullname", "Unknown Course")
        course_id = str(course["id"])
        activity_id = str(activity.get("id", ""))
        activity_name = activity.get("name", "Unnamed Activity")
        activity_url = activity.get("activity_url", "")
        content_data = activity.get("content_data") or {}
        entries = content_data.get("entries") or []

        results: list[dict] = []
        for entry in entries:
            concept = (entry.get("concept") or "").strip()
            definition = entry.get("definition") or ""
            if not concept and not definition.strip():
                continue
            entry_id = str(entry.get("id", ""))

            html_content = (
                f"<h1>{html.escape(course_name)} &gt; {html.escape(activity_name)}"
                f" &gt; {html.escape(concept)}</h1>\n"
                f"<h2>{html.escape(concept)}</h2>\n{self.sanitize_html(definition)}"
            )
            filename = f"moodle_glossary_{activity_id}_{entry_id}.html"
            file_path = temp_dir / filename
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(html_content)

            results.append(
                {
                    "local_path": file_path,
                    "storage_filename": filename,
                    "filename": f"{course_name} > {activity_name} > {concept}",
                    "source_url": activity_url,
                    "mime_type": "text/html",
                    "file_id": (
                        f"moodle_glossary_{course_id}_{activity_id}_{entry_id}"
                    ),
                }
            )
        return results

    def _download_entire_course(
        self,
        client: MoodleExportClient,
        course_id: str,
        temp_dir: Path,
        datasource_id: str,
        owner_id: str,
        moodle_domain: str,
    ) -> tuple[int, list[PrunedFile]] | None:
        """Download all files from a course and upload the manifest.

        Returns (files_downloaded, pruned), where pruned is a list of
        {"file_id", "basename"} records for stale objects removed from
        storage, so the caller can delete the matching documents from the
        vector index by stable file_id where known, basename otherwise.
        Returns None when the course is not in Moodle's export.
        """
        try:
            response = client.export_course(int(course_id))
            course = response.get("course")
            if not course:
                logger.error(f"Course {course_id} not found")
                return None
            course = unescape_course_names(course)

            logger.info(f"Downloading course: {course['fullname']} (ID: {course_id})")
            course_name = course.get("fullname", "Unknown Course")
            files_downloaded = 0

            # manifest maps S3 filenames to metadata (source_url, display name)
            # for both attached files and extracted text content
            domain_clean = _clean_moodle_domain(moodle_domain)
            base_path = get_connection_path(owner_id, datasource_id)
            course_path = f"{base_path}/moodle/{domain_clean}/course_{course_id}"
            # snapshot the existing manifest before it's overwritten so we can
            # recover the stable file_id of any object we prune (used for
            # rename-proof index deletion)
            old_manifest = self._load_text_content_manifest(course_path)
            manifest: dict = {}

            for section in course.get("sections", []):
                section_num = section.get("section_number", 0)
                for activity in section.get("activities", []):
                    activity_id = str(activity["id"])
                    activity_name = activity.get("name", "Unnamed Activity")
                    activity_url = activity.get("activity_url", "")
                    activity_files = activity.get("files", [])
                    # a failed download raises and fails the course sync
                    # before the manifest and prune below, so a file is never
                    # kept in storage but silently left out of the index
                    for file_info in activity_files:
                        file_id = str(file_info["id"])
                        filename = file_info["filename"]
                        local_file_path = temp_dir / f"{file_id}_{filename}"

                        client.download_file(
                            file_info["download_url"],
                            local_file_path,
                            show_progress=False,
                        )
                        storage_path = self._course_file_storage_path(
                            owner_id,
                            datasource_id,
                            moodle_domain,
                            course_id,
                            section_num,
                            activity_id,
                            file_id,
                            filename,
                        )
                        self._upload_file_to_storage(local_file_path, storage_path)
                        s3_basename = Path(storage_path).name
                        manifest[s3_basename] = {
                            "source_url": activity_url,
                            "filename": (
                                f"{course_name} > {activity_name} > {filename}"
                            ),
                            "file_id": (
                                f"moodle_file_{course_id}_{activity_id}_{file_id}"
                            ),
                            # Moodle's contenthash from the export;
                            # reconcile compares it to detect in-place
                            # file edits without downloading
                            "content_hash": file_info.get("hash"),
                        }
                        files_downloaded += 1
                        local_file_path.unlink()

            text_items = self.extract_text_content(
                course,
                temp_dir,
                datasource_id,
                owner_id,
                moodle_domain,
            )

            if text_items:
                text_content_prefix = f"{course_path}/{TEXT_CONTENT_DIR}"
                for item in text_items:
                    storage_path = f"{text_content_prefix}/{item['storage_filename']}"
                    self._upload_file_to_storage(item["local_path"], storage_path)
                    manifest[item["storage_filename"]] = {
                        "source_url": item["source_url"],
                        "filename": item["filename"],
                        "file_id": item.get("file_id"),
                        # hash of the generated HTML; reconcile regenerates it
                        # from a fresh export and compares to detect text edits
                        "content_hash": _hash_file(item["local_path"]),
                    }
                    item["local_path"].unlink(missing_ok=True)
                logger.info(
                    f"Uploaded {len(text_items)} text content files for "
                    f"course {course_id}"
                )

            # written even when empty ({}), so a present manifest always
            # means the course synced
            manifest_path = temp_dir / MANIFEST_NAME
            with open(manifest_path, "w", encoding="utf-8") as f:
                json.dump(manifest, f)
            manifest_storage = f"{course_path}/{MANIFEST_NAME}"
            self._upload_file_to_storage(manifest_path, manifest_storage)
            logger.info(
                f"Uploaded manifest with {len(manifest)} entries for course {course_id}"
            )

            # Reconcile storage against the live course export: objects that
            # are no longer part of the course (a file removed or replaced
            # upstream, or left at its old section after its activity moved)
            # are stale leftovers that would otherwise be re-ingested. The
            # expected set is built from the export itself, not the
            # download-gated manifest, so a file that merely failed to
            # download this run stays expected and is kept.
            expected_paths = _expected_course_paths(
                course, [item["storage_filename"] for item in text_items]
            )
            pruned_basenames = self._prune_stale_course_objects(
                course_path, expected_paths
            )
            # carry each pruned object's stable file_id (recovered from the
            # pre-sync manifest) so the index delete can match on it instead of
            # the filename, which a converter may have changed
            pruned: list[PrunedFile] = [
                {
                    "file_id": old_manifest.get(basename, {}).get("file_id"),
                    "basename": basename,
                }
                for basename in pruned_basenames
            ]

            return files_downloaded, pruned
        except (
            MoodleAuthenticationError,
            MoodleConnectionError,
            MoodleAccessException,
            StorageListingError,
            InvalidCourseManifestError,
        ):
            raise
        except Exception as e:
            logger.error(f"Error downloading course {course_id}: {e}")
            raise MoodleConnectionError(f"Error during course download: {e}")

    def _prune_stale_course_objects(
        self, course_path: str, expected_paths: set[str]
    ) -> list[str]:
        """Delete storage objects under course_path no longer in the course.

        expected_paths holds course-relative paths derived from the live
        Moodle export, so only objects genuinely removed/replaced upstream, or
        left at an old section after their activity moved, are deleted; the
        manifest is always kept. Only reached after a successful export, so an
        empty expected set means the course was genuinely emptied upstream,
        its stale objects are still pruned (logged at warning so a mass delete
        stays visible).

        Returns the basenames of pruned objects that are gone from the course,
        so the caller can delete the matching documents from the vector index
        too. An old copy of a moved file is deleted from storage but not
        returned: it shares its basename and file_id with the current copy,
        whose documents the index delete would otherwise drop.
        """
        listing_prefix = _course_listing_prefix(course_path)
        try:
            objects = list(
                self.storage.list_objects(self.config.bucket_name, listing_prefix)
            )
        except Exception as e:
            logger.warning(f"Could not list {course_path} for pruning: {e}")
            return []

        if not expected_paths and objects:
            logger.warning(
                f"Course at {course_path} has no current files in the export; "
                f"pruning all stale objects"
            )

        expected_basenames = {Path(path).name for path in expected_paths}
        pruned: list[str] = []
        removed = 0
        for obj in objects:
            obj_name = str(obj.object_name)
            relative_path = obj_name.removeprefix(listing_prefix)
            if relative_path == MANIFEST_NAME or relative_path in expected_paths:
                continue
            try:
                self.storage.remove_object(self.config.bucket_name, obj_name)
                logger.info(f"Pruned stale course object: {obj_name}")
            except Exception as e:
                logger.warning(f"Failed to prune {obj_name}: {e}")
                continue
            removed += 1
            basename = Path(obj_name).name
            if basename not in expected_basenames:
                pruned.append(basename)
        if removed:
            logger.info(
                f"Pruned {removed} stale object(s) under {course_path}, "
                f"{len(pruned)} gone from the course"
            )
        return pruned

    def _course_file_storage_path(
        self,
        owner_id: str,
        datasource_id: str,
        moodle_domain: str,
        course_id: str,
        section_num: int,
        activity_id: str,
        file_id: str,
        filename: str,
    ) -> str:
        domain_clean = _clean_moodle_domain(moodle_domain)
        base_path = get_connection_path(owner_id, datasource_id)
        return (
            f"{base_path}/moodle/{domain_clean}/course_{course_id}/"
            f"{_course_file_relative_path(section_num, activity_id, file_id, filename)}"
        )

    def _upload_file_to_storage(self, local_file_path: Path, storage_path: str) -> None:
        # one PUT straight to the object key, without listing the bucket
        try:
            self.storage._upload_with_retry(
                self.config.bucket_name, storage_path, local_file_path
            )
        except Exception as e:
            logger.error(f"Error uploading to storage: {e}")
            raise

    def ensure_content(
        self,
        datasource: dict,
        owner_id: str,
        selected_files: list[str],
        force: bool,
    ) -> tuple[int, list[PrunedFile], list[CourseResult]]:
        """Download anything in selected_files that's not already in storage.

        Returns (files_downloaded, pruned, course_results). pruned is a list
        of {"file_id", "basename"} records for stale objects removed from
        storage during the course refresh; the caller deletes the matching
        documents from the vector index. Every course is tried; when any
        failed, the first failure is re-raised after the last course with
        the course results attached.
        """
        moodle_domain = datasource.get("moodle_domain")
        moodle_token = datasource.get("moodle_token")
        datasource_id = datasource["datasource_id"]
        allow_private = datasource.get("owner_role") == "admin"

        if not moodle_domain or not moodle_token:
            raise ValueError("Missing Moodle configuration")

        self.test_connection(
            moodle_domain, moodle_token, allow_private_networks=allow_private
        )
        client = self.build_client(
            moodle_domain, moodle_token, allow_private_networks=allow_private
        )

        for selection in selected_files:
            if not selection.startswith("course:"):
                logger.warning(
                    f"Ignoring unsupported non-course selection: {selection}"
                )

        files_downloaded = 0
        pruned_records: list[PrunedFile] = []
        results: list[CourseResult] = []
        first_error: Exception | None = None

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_dir_path = Path(temp_dir)

            for course_id in selected_course_ids(selected_files):
                try:
                    check = self._course_needs_reconcile(
                        client, datasource_id, owner_id, course_id, moodle_domain, force
                    )
                    download = (
                        self._download_entire_course(
                            client,
                            course_id,
                            temp_dir_path,
                            datasource_id,
                            owner_id,
                            moodle_domain,
                        )
                        if check == "reconcile"
                        else None
                    )
                except Exception as e:
                    logger.error(f"Content refresh of course {course_id} failed: {e}")
                    results.append(
                        _course_result(
                            datasource_id, course_id, CourseSyncOutcome.FAILED, e
                        )
                    )
                    first_error = first_error or e
                    continue

                if check == "absent":
                    outcome = CourseSyncOutcome.ABSENT
                elif check == "current":
                    outcome = CourseSyncOutcome.UNCHANGED
                elif download is None:
                    outcome = CourseSyncOutcome.ABSENT
                else:
                    downloaded, pruned = download
                    files_downloaded += downloaded
                    pruned_records.extend(pruned)
                    outcome = CourseSyncOutcome.DOWNLOADED
                results.append(_course_result(datasource_id, course_id, outcome, None))

        if first_error is not None:
            attach_course_results(first_error, results)
            raise first_error

        if files_downloaded == 0 and not pruned_records:
            logger.info("All selected content is already available")
        return files_downloaded, pruned_records, results

    def _course_needs_reconcile(
        self,
        client: MoodleExportClient,
        datasource_id: str,
        owner_id: str,
        course_id: str,
        moodle_domain: str,
        force: bool,
    ) -> CourseCheck:
        """Return "reconcile" when storage diverges from the export, "current"
        when it matches, and "absent" when the course is not in the export.

        Triggers a re-download (which rebuilds the manifest and prunes stale
        objects) when:

        - the course manifest is missing (a course never synced, or an empty
          course synced before empty manifests were written), or

        - objects are missing from storage or storage still holds objects no
          longer in the course (added/deleted/replaced upstream), or
        - content changed in place: a file's export contenthash, or the hash
          of an activity/section text regenerated from the export, no longer
          matches what the manifest recorded at download time, or
        - a display name changed: the course/activity rename leaves a
          file's bytes untouched, but the manifest filename no longer
          matches the one built from the current export.

        Without the content-hash checks an in-place edit keeps its object
        name, so an incremental sync would keep serving the stale version
        forever; without the display-name check a rename of a file-only
        activity changes nothing hashable, so citations would keep the old
        name forever. Everything here works off the export response and the
        manifest: no file is downloaded to decide.
        """
        # a forced sync re-downloads, and the download reports an absent course
        if force:
            return "reconcile"

        try:
            response = client.export_course(int(course_id))
            course = response.get("course")
            if not course:
                return "absent"
            course = unescape_course_names(course)

            domain_clean = _clean_moodle_domain(moodle_domain)
            base_path = get_connection_path(owner_id, datasource_id)
            course_path = f"{base_path}/moodle/{domain_clean}/course_{course_id}"
            manifest = self._load_text_content_manifest(course_path)
            if not manifest and not self._manifest_exists(course_path):
                logger.info(f"Course {course_id} has no manifest, needs reconcile")
                return "reconcile"

            # expected basename → content hash. Files use the export's
            # contenthash (None when an older export plugin omits it, which
            # disables the changed-check for that file); text items are
            # regenerated locally and hashed like _download_entire_course does.
            expected_hashes: dict[str, str | None] = {}
            # expected basename → display filename, built exactly like the
            # manifest entries so a mismatch means a rename upstream
            expected_names: dict[str, str] = {}
            course_name = course.get("fullname", "Unknown Course")
            for section in course.get("sections", []):
                for activity in section.get("activities", []):
                    activity_name = activity.get("name", "Unnamed Activity")
                    for file_info in activity.get("files", []):
                        basename = f"file_{file_info['id']}_{file_info['filename']}"
                        expected_hashes[basename] = file_info.get("hash")
                        expected_names[basename] = (
                            f"{course_name} > {activity_name} > {file_info['filename']}"
                        )
            with tempfile.TemporaryDirectory() as text_temp_dir:
                text_items = self.extract_text_content(
                    course,
                    Path(text_temp_dir),
                    datasource_id,
                    owner_id,
                    moodle_domain,
                )
                for item in text_items:
                    expected_hashes[item["storage_filename"]] = _hash_file(
                        item["local_path"]
                    )
                    expected_names[item["storage_filename"]] = item["filename"]
            expected_paths = _expected_course_paths(
                course, [item["storage_filename"] for item in text_items]
            )

            # course-relative paths, so a file left at its old section after
            # its activity moved counts as stale (and its new path as missing)
            listing_prefix = _course_listing_prefix(course_path)
            actual_paths: set[str] = set()
            try:
                for obj in self.storage.list_objects(
                    self.config.bucket_name, listing_prefix
                ):
                    relative_path = str(obj.object_name).removeprefix(listing_prefix)
                    if relative_path != MANIFEST_NAME:
                        actual_paths.add(relative_path)
            except Exception as e:
                # an empty or partial listing would make every object look
                # missing and re-download the whole course
                raise StorageListingError(
                    f"Failed to list storage objects for course {course_id} "
                    f"under {course_path}: {e}"
                ) from e
            actual_basenames = {Path(path).name for path in actual_paths}

            missing = expected_paths - actual_paths
            stale = actual_paths - expected_paths
            changed = {
                basename
                for basename, expected_hash in expected_hashes.items()
                if basename in actual_basenames
                and expected_hash
                and manifest.get(basename, {}).get("content_hash") != expected_hash
            }
            # only compare names for objects the manifest knows: an entry
            # missing from the manifest is already handled by the hash check
            renamed = {
                basename
                for basename, expected_name in expected_names.items()
                if basename in actual_basenames
                and basename in manifest
                and manifest[basename].get("filename") != expected_name
            }
            if missing or stale or changed or renamed:
                logger.info(
                    f"Course {course_id} needs reconcile: {len(missing)} missing, "
                    f"{len(stale)} stale, {len(changed)} changed, "
                    f"{len(renamed)} renamed object(s)"
                )
                return "reconcile"
            return "current"
        except (
            MoodleAuthenticationError,
            MoodleConnectionError,
            StorageListingError,
            InvalidCourseManifestError,
        ):
            raise
        except Exception as e:
            # an export the check cannot read (unexpected shape, text
            # extraction failure) falls back to the re-download, which
            # rebuilds the course from the same export and raises on its own
            # if it cannot
            logger.warning(f"Error checking course {course_id}, will re-download: {e}")
            return "reconcile"

    def collect_files(self, datasource: dict, owner_id: str) -> list[dict]:
        """Enumerate files for ingestion under this Moodle datasource.

        Always returns path/filename/mime_type; adds source_url/file_id
        when text_content_manifest.json enriches them.
        """
        selected_files = datasource.get("selected_files", [])
        datasource_id = datasource.get("datasource_id")
        ds_owner_id = datasource.get("owner_id", owner_id)

        if not selected_files:
            logger.warning(f"No selected files for datasource {datasource_id}")
            return []

        if not datasource_id:
            raise ValueError(
                f"Moodle datasource has selected files but no datasource_id "
                f"(owner_id={ds_owner_id}, selected_files={len(selected_files)})"
            )

        base_path = get_connection_path(ds_owner_id, datasource_id)
        domain_clean = _clean_moodle_domain(datasource.get("moodle_domain", ""))

        objects: list[dict] = []
        for selection in selected_files:
            if selection.startswith("course:"):
                objects.extend(
                    self._collect_course_files(base_path, domain_clean, selection)
                )
            else:
                logger.warning(
                    f"Ignoring unsupported non-course selection: {selection}"
                )
        return objects

    def _collect_course_files(
        self, base_path: str, domain_clean: str, course_selection: str
    ) -> list[dict]:
        course_id = course_selection.split(":")[1]
        course_path = f"{base_path}/moodle/{domain_clean}/course_{course_id}"
        manifest = self._load_text_content_manifest(course_path)

        objects: list[dict] = []
        for obj, meta in self._list_course_objects(course_path, course_id, manifest):
            obj_name = str(obj.object_name)
            obj_basename = Path(obj_name).name
            entry: dict = {
                "path": Path(obj_name),
                "filename": obj_basename,
                "mime_type": None,
                "content_etag": object_etag(obj),
            }
            if meta is not None:
                entry["filename"] = meta.get("filename", obj_basename)
                entry["source_url"] = meta.get("source_url")
                entry["file_id"] = meta.get("file_id")
                if "/text_content/" in obj_name:
                    entry["mime_type"] = "text/html"
            objects.append(entry)
        return objects

    def list_course_objects_for_export(
        self, course: ExportCourseRef
    ) -> list[ExportObject]:
        """The cached objects of one course, for a chatbot export.

        Raises MissingCourseCacheError when the course has no manifest (it
        never synced, or its cache was deleted outside a sync). Lists with
        the same rules as ingestion, with sizes from the listing.
        """
        base_path = get_connection_path(course["owner_id"], course["datasource_id"])
        domain_clean = _clean_moodle_domain(course["moodle_domain"])
        course_id = course["course_id"]
        course_path = f"{base_path}/moodle/{domain_clean}/course_{course_id}"
        if not self._manifest_exists(course_path):
            raise MissingCourseCacheError(
                f"Course {course_id} has no {MANIFEST_NAME} under {course_path}"
            )
        manifest = self._load_text_content_manifest(course_path)

        return [
            {
                "key": str(obj.object_name),
                "filename": (
                    meta.get("filename", Path(str(obj.object_name)).name)
                    if meta is not None
                    else Path(str(obj.object_name)).name
                ),
                "size": int(obj.size or 0),
                "is_text": "/text_content/" in str(obj.object_name),
            }
            for obj, meta in self._list_course_objects(course_path, course_id, manifest)
        ]

    def _list_course_objects(
        self, course_path: str, course_id: str, manifest: dict
    ) -> list[tuple[Object, dict | None]]:
        """The course's objects with their manifest entry (None when the
        manifest does not know them), manifest object excluded.

        The manifest is rebuilt from the course's *current* files on every
        sync, so when present it is the authoritative set. Objects left in
        storage but absent from it are stale leftovers from a prior sync
        (a file replaced or removed upstream); re-ingesting them would
        surface citations with no file_id/source_url. Only fall back to
        listing everything unenriched when the manifest is empty (first
        sync under older workers, or a course with no content).
        """
        enforce_manifest = bool(manifest)
        objects: list[tuple[Object, dict | None]] = []
        skipped_stale = 0
        try:
            for obj in self.storage.list_objects(
                self.config.bucket_name, _course_listing_prefix(course_path)
            ):
                obj_basename = Path(str(obj.object_name)).name
                if obj_basename == MANIFEST_NAME:
                    continue
                meta = manifest.get(obj_basename)
                if enforce_manifest and meta is None:
                    skipped_stale += 1
                    logger.info(
                        f"Skipping stale object absent from manifest: {obj_basename}"
                    )
                    continue
                objects.append((obj, meta))
        except Exception as e:
            # a partial listing must fail the job: the sync deletes indexed
            # chunks for anything absent from this list, so degrading here
            # would silently wipe the course from the index
            raise StorageListingError(
                f"Failed to list storage objects for course {course_id} "
                f"under {course_path}: {e}"
            ) from e
        logger.info(
            f"Found {len(objects)} files for course {course_id} "
            f"({skipped_stale} stale object(s) skipped)"
        )
        return objects

    def _manifest_exists(self, course_path: str) -> bool:
        """True when the course manifest object exists.

        Only NoSuchKey means absent; any other S3 error raises
        StorageListingError, since a wrong answer would hide a never-synced
        course.
        """
        manifest_path = f"{course_path}/{MANIFEST_NAME}"
        try:
            self.storage.client.stat_object(self.config.bucket_name, manifest_path)
        except S3Error as e:
            if e.code == "NoSuchKey":
                return False
            raise StorageListingError(
                f"Failed to stat manifest {manifest_path}: {e}"
            ) from e
        return True

    def _load_text_content_manifest(self, course_path: str) -> dict:
        """Load the per-course manifest mapping S3 basenames to metadata.

        A missing manifest (NoSuchKey: first sync or no text content) returns
        {}. Any other S3 error raises StorageListingError and an unreadable
        manifest raises InvalidCourseManifestError: callers use the manifest
        to filter stale objects and to recover file_ids for pruning, so
        degrading to {} would ingest stale objects and lose those file_ids.
        """
        manifest_path = f"{course_path}/text_content_manifest.json"
        try:
            response = self.storage.client.get_object(
                self.config.bucket_name, manifest_path
            )
        except S3Error as e:
            if e.code == "NoSuchKey":
                logger.debug(
                    f"No text_content_manifest.json at {manifest_path} "
                    f"(first sync or no text content)"
                )
                return {}
            raise StorageListingError(
                f"Failed to read manifest {manifest_path}: {e}"
            ) from e
        try:
            manifest = json.loads(response.read())
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise InvalidCourseManifestError(
                f"Manifest {manifest_path} is not valid JSON: {e}. Delete it "
                f"and run a forced sync to rebuild it"
            ) from e
        finally:
            response.close()
            response.release_conn()
        if not isinstance(manifest, dict):
            raise InvalidCourseManifestError(
                f"Manifest {manifest_path} is a {type(manifest).__name__}, "
                f"expected a JSON object. Delete it and run a forced sync to "
                f"rebuild it"
            )
        logger.info(
            f"Loaded manifest with {len(manifest)} text content "
            f"entries from {manifest_path}"
        )
        return manifest


def _course_listing_prefix(course_path: str) -> str:
    """S3 prefix that lists one course folder and nothing else.

    S3 prefixes are plain string matches, so without the trailing slash
    `course_1` would also list `course_10/`, `course_11/`, ... and pruning
    course 1 would delete those courses' files.
    """
    return f"{course_path}/"


def _clean_moodle_domain(moodle_domain: str) -> str:
    """Flatten a Moodle URL into something safe for an S3 path segment."""
    return moodle_domain.replace("://", "_").replace("/", "_").strip("_")
