"""Starting chatbot exports and reading their state.

An export is a Job of type export with no knowledge_base_id: the chatbot id
is in its input_params, so the code that finds, shows, cancels and stalls a
knowledge base's indexing job never sees it. The API collects everything the
archive needs into an ExportJobMessage and the sync worker builds the zip.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from sqlmodel import Session, col, func, select

from app.api_v2.routes.chatbots.schemas import ExportBlockedCourse
from app.core.advisory_lock import uuid_advisory_lock
from app.core.config import settings
from app.core.metrics import (
    CHATBOT_ARCHIVE_EXPORTS,
    ERROR_KIND_AUTH,
    EXPORT_OUTCOME_BLOCKED_NEVER_SYNCED,
    EXPORT_OUTCOME_BLOCKED_RUNNING,
    EXPORT_OUTCOME_FAILED,
    classify_error_kind,
)
from app.core.storage import StorageManager, get_export_path
from app.models.enums import (
    ExportBlockReason,
    ExportErrorCode,
    FileStatus,
    JobStatus,
    JobType,
    SourceType,
)
from app.models.tables import (
    Chatbot,
    DataSource,
    Job,
    LibraryUrl,
    MoodleCourse,
    UploadedFile,
)
from app.repositories.job import JobRepository
from app.services.chatbot_archive_format import (
    CHATBOT_DIR,
    FORMAT_ID,
    IMPORT_MAX_ARCHIVE_BYTES,
    SCHEMA_VERSION,
    sanitize_segment,
)
from app.services.chatbot_archive_models import (
    ExportBranding,
    ExportFile,
    ExportJobMessage,
    ExportLibraryRules,
    ExportMoodleCourse,
    ExportSkippedSelection,
    ManifestBase,
    ManifestChatbot,
    ManifestReindexSchedule,
    ManifestUrl,
    SkippedSelectionReason,
)
from app.services.chatbot_service import (
    ChatbotService,
    parse_opening_question,
    parse_prompt_suggestions,
)
from app.services.file_upload_service import (
    LIBRARY_MAX_FILE_BYTES,
    LIBRARY_SUPPORTED_EXTENSIONS,
)
from app.services.persona_service import get_persona_for_chatbot
from app.services.selection_service import SelectionService

logger = logging.getLogger(__name__)

EXPORT_QUEUE = "export_jobs"

_ACTIVE_STATUSES = (JobStatus.PENDING.value, JobStatus.RUNNING.value)
_TERMINAL_STATUSES = (
    JobStatus.COMPLETED.value,
    JobStatus.FAILED.value,
    JobStatus.STALLED.value,
    JobStatus.CANCELLED.value,
)
_WEEKDAYS = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


class ExportJobParams(BaseModel):
    """input_params of an export job."""

    chatbot_id: UUID
    archive_key: str
    # download file name, <chatbot name>-<YYYY-MM-DD>.zip
    archive_name: str


class ExportJobSummary(BaseModel):
    """result_summary of an export job. Completion sets the size and entry
    count, failure the error code and course, and the retention sweep the
    deletion time."""

    size_bytes: int | None = None
    entry_count: int | None = None
    error_code: ExportErrorCode | None = None
    course_name: str | None = None
    archive_deleted_at: datetime | None = None


@dataclass(frozen=True)
class ExportStarted:
    job_id: UUID


@dataclass(frozen=True)
class ExportAlreadyRunning:
    job_id: UUID


@dataclass(frozen=True)
class ExportBlocked:
    courses: list[ExportBlockedCourse]


@dataclass(frozen=True)
class ExportPublishFailed:
    job_id: UUID


StartExportResult = (
    ExportStarted | ExportAlreadyRunning | ExportBlocked | ExportPublishFailed
)


def export_params(job: Job) -> ExportJobParams:
    if job.input_params is None:
        raise ValueError(f"Export job {job.id} has no input_params")
    return ExportJobParams.model_validate_json(job.input_params)


def export_summary(job: Job) -> ExportJobSummary:
    if job.result_summary is None:
        return ExportJobSummary()
    return ExportJobSummary.model_validate_json(job.result_summary)


def is_over_import_cap(size_bytes: int) -> bool:
    return size_bytes > IMPORT_MAX_ARCHIVE_BYTES


def archive_available(job: Job) -> bool:
    """Completed, and the retention sweep has not deleted the archive."""
    return (
        job.status == JobStatus.COMPLETED.value
        and export_summary(job).archive_deleted_at is None
    )


def archive_expires_at(job: Job, retention_hours: int) -> datetime | None:
    """When the retention sweep deletes the job's archive: retention_hours
    after the job ended, the age `sweep_expired_export_archives` uses. The
    hourly sweep can delete it up to an hour later. None when the archive is
    not available or the sweep is disabled."""
    if retention_hours <= 0 or not archive_available(job):
        return None
    ended_at = job.completed_at or job.progress_updated_at or job.created_at
    return ended_at + timedelta(hours=retention_hours)


def archive_name(chatbot_name: str, day: datetime) -> str:
    return sanitize_segment(f"{chatbot_name}-{day.strftime('%Y-%m-%d')}.zip")


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


def _schedule_text(schedule: ManifestReindexSchedule | None, timezone: str) -> str:
    if schedule is None:
        return "Not scheduled."
    time_of_day = f"{schedule.hour or 0:02d}:{schedule.minute:02d} ({timezone})"
    if schedule.frequency == "weekly" and schedule.day_of_week is not None:
        return f"Weekly on {_WEEKDAYS[schedule.day_of_week]} at {time_of_day}."
    if schedule.frequency == "monthly" and schedule.day_of_month is not None:
        return f"Monthly on day {schedule.day_of_month} at {time_of_day}."
    return f"{schedule.frequency} at {time_of_day}."


def render_settings_markdown(
    chatbot: ManifestChatbot, persona_prompt: str | None, timezone: str
) -> str:
    """chatbot/settings.md: the chatbot's settings for a person reading the
    archive without Alice."""
    questions = [
        f"- {lang}: {question}" for lang, question in chatbot.opening_question.items()
    ] or ["None."]
    suggestions = [
        f"- {lang}: {suggestion}"
        for lang, items in chatbot.prompt_suggestions.items()
        for suggestion in items
    ] or ["None."]
    lines = [
        f"# {chatbot.name}",
        "",
        chatbot.description or "No description.",
        "",
        "## Persona",
        "",
        f"Type: {chatbot.persona_type}",
        "",
        persona_prompt or "No persona prompt.",
        "",
        "## Welcome",
        "",
        "Opening question:",
        "",
        *questions,
        "",
        "Prompt suggestions:",
        "",
        *suggestions,
        "",
        "## Answers",
        "",
        f"- Cite sources: {_yes_no(chatbot.cite_sources)}",
        f"- Force OCR on documents: {_yes_no(chatbot.force_ocr)}",
        f"- Keep conversations between visits: {_yes_no(chatbot.persist_session)}",
        f"- Personal data filter: {_yes_no(chatbot.pii_filter_enabled)}",
        "",
        "## Appearance",
        "",
        f"- Accent colour: {chatbot.accent_color or 'default'}",
        f"- Header colour: {chatbot.header_color or 'default'}",
        f"- Avatar: {chatbot.avatar_path or 'none'}",
        f"- Header logo: {chatbot.header_logo_path or 'none'}",
        "",
        "## Reindex schedule",
        "",
        _schedule_text(chatbot.reindex_schedule, timezone),
        "",
    ]
    return "\n".join(lines)


def _branding_archive_path(name: str, storage_path: str | None) -> str | None:
    if storage_path is None:
        return None
    return f"{CHATBOT_DIR}/{name}{PurePosixPath(storage_path).suffix}"


def manifest_chatbot(chatbot: Chatbot) -> ManifestChatbot:
    """The exported settings, as stored (see EXPORTED_CHATBOT_FIELDS)."""
    schedule = (
        ManifestReindexSchedule(
            frequency=chatbot.reindex_schedule_frequency,
            day_of_week=chatbot.reindex_schedule_day_of_week,
            day_of_month=chatbot.reindex_schedule_day_of_month,
            hour=chatbot.reindex_schedule_hour,
            minute=chatbot.reindex_schedule_minute,
        )
        if chatbot.reindex_schedule_enabled
        else None
    )
    return ManifestChatbot(
        name=chatbot.name,
        description=chatbot.description,
        persona_type=chatbot.persona_type,
        custom_persona=chatbot.custom_persona,
        prompt_suggestions={
            lang.value: items
            for lang, items in parse_prompt_suggestions(
                chatbot.prompt_suggestions
            ).items()
        },
        opening_question={
            lang.value: question
            for lang, question in parse_opening_question(
                chatbot.opening_question
            ).items()
        },
        cite_sources=chatbot.cite_sources,
        force_ocr=chatbot.force_ocr,
        persist_session=chatbot.persist_session,
        pii_filter_enabled=chatbot.pii_filter_enabled,
        accent_color=chatbot.accent_color,
        header_color=chatbot.header_color,
        avatar_path=_branding_archive_path("avatar", chatbot.avatar_storage_path),
        header_logo_path=_branding_archive_path(
            "header-logo", chatbot.header_logo_storage_path
        ),
        reindex_schedule=schedule,
    )


@dataclass(frozen=True)
class _LinkedSources:
    file_ids: list[UUID]
    url_ids: list[UUID]
    # (Moodle datasource, selected course id)
    courses: list[tuple[DataSource, str]]


class ChatbotExportService:
    """Starts exports of a chatbot and finds its export jobs."""

    def __init__(self, session: Session, broker: Any) -> None:
        self.session = session
        self.broker = broker

    def export_jobs(self, chatbot: Chatbot) -> list[Job]:
        """The chatbot's export jobs, newest first."""
        statement = (
            select(Job)
            .where(
                Job.job_type == JobType.EXPORT.value,
                Job.user_id == chatbot.owner_id,
            )
            .order_by(col(Job.created_at).desc())
        )
        return [
            job
            for job in self.session.exec(statement)
            if export_params(job).chatbot_id == chatbot.id
        ]

    def latest_export(self, chatbot: Chatbot) -> Job | None:
        return next(iter(self.export_jobs(chatbot)), None)

    def running_export(self, chatbot: Chatbot) -> Job | None:
        return next(
            (j for j in self.export_jobs(chatbot) if j.status in _ACTIVE_STATUSES),
            None,
        )

    def find_export(self, chatbot: Chatbot, job_id: UUID) -> Job | None:
        return next((j for j in self.export_jobs(chatbot) if j.id == job_id), None)

    def _linked_sources(self, chatbot: Chatbot) -> _LinkedSources:
        file_ids: list[UUID] = []
        url_ids: list[UUID] = []
        courses: list[tuple[DataSource, str]] = []
        links = ChatbotService(self.session).get_knowledge_base_links(
            chatbot.knowledge_base_id
        )
        for link in links:
            datasource = self.session.get(DataSource, link.datasource_id)
            if datasource is None:
                continue
            selections = SelectionService.parse_selections(link.selection)
            if datasource.source_type == SourceType.FILE:
                file_ids.extend(SelectionService.extract_file_ids(selections))
            elif datasource.source_type == SourceType.URL:
                url_ids.extend(SelectionService.extract_url_ids(selections))
            elif datasource.source_type == SourceType.MOODLE:
                courses.extend(
                    (datasource, course_id)
                    for course_id in SelectionService.extract_course_ids(selections)
                )
        return _LinkedSources(file_ids=file_ids, url_ids=url_ids, courses=courses)

    @staticmethod
    def _moodle_course(datasource: DataSource, course_id: str) -> MoodleCourse | None:
        if datasource.moodle_config is None:
            return None
        return next(
            (
                c
                for c in datasource.moodle_config.moodle_courses
                if c.moodle_course_id == course_id
            ),
            None,
        )

    def blocked_courses(self, chatbot: Chatbot) -> list[ExportBlockedCourse]:
        """Selected courses with no MoodleCourse row, or that never synced."""
        blocked: list[ExportBlockedCourse] = []
        for datasource, course_id in self._linked_sources(chatbot).courses:
            course = self._moodle_course(datasource, course_id)
            if course is None:
                blocked.append(
                    ExportBlockedCourse(
                        course_id=course_id,
                        course_name=None,
                        reason=ExportBlockReason.NOT_IN_MOODLE,
                        last_error=None,
                        auth_error=False,
                    )
                )
            elif course.content_last_sync is None:
                last_error = course.content_sync_error
                blocked.append(
                    ExportBlockedCourse(
                        course_id=course_id,
                        course_name=course.moodle_course_name,
                        reason=ExportBlockReason.NEVER_SYNCED,
                        last_error=last_error,
                        auth_error=last_error is not None
                        and classify_error_kind(last_error) == ERROR_KIND_AUTH,
                    )
                )
        return blocked

    def build_export_message(
        self, chatbot: Chatbot, job_id: UUID, archive_key: str
    ) -> ExportJobMessage:
        """The export message, from allowlisted fields only. Call it once no
        selected course is blocked."""
        sources = self._linked_sources(chatbot)
        files, skipped = self._export_files(sources.file_ids)
        urls, skipped_urls = self._export_urls(sources.url_ids)
        chatbot_fields = manifest_chatbot(chatbot)
        return ExportJobMessage(
            job_id=job_id,
            owner_id=chatbot.owner_id,
            archive_key=archive_key,
            manifest_base=ManifestBase(
                format=FORMAT_ID,
                schema_version=SCHEMA_VERSION,
                source_timezone=settings.SCHEDULER_TIMEZONE,
                chatbot=chatbot_fields,
            ),
            settings_markdown=render_settings_markdown(
                chatbot_fields,
                get_persona_for_chatbot(chatbot),
                settings.SCHEDULER_TIMEZONE,
            ),
            branding=ExportBranding(
                avatar=chatbot.avatar_storage_path,
                header_logo=chatbot.header_logo_storage_path,
            ),
            files=files,
            skipped_selections=skipped + skipped_urls,
            moodle_courses=self._export_courses(sources.courses),
            urls=urls,
            library_rules=ExportLibraryRules(
                accepted_extensions=sorted(LIBRARY_SUPPORTED_EXTENSIONS),
                max_file_bytes=LIBRARY_MAX_FILE_BYTES,
            ),
        )

    def _export_files(
        self, file_ids: list[UUID]
    ) -> tuple[list[ExportFile], list[ExportSkippedSelection]]:
        files: list[ExportFile] = []
        skipped: list[ExportSkippedSelection] = []
        for file_id in file_ids:
            selection = SelectionService.build_file_selection(file_id)
            uploaded = self.session.get(UploadedFile, file_id)
            if uploaded is None:
                skipped.append(
                    ExportSkippedSelection(
                        selection=selection,
                        reason=SkippedSelectionReason.FILE_NOT_FOUND,
                    )
                )
            elif uploaded.status != FileStatus.UPLOADED or not uploaded.storage_path:
                skipped.append(
                    ExportSkippedSelection(
                        selection=selection,
                        reason=SkippedSelectionReason.FILE_NOT_UPLOADED,
                    )
                )
            else:
                files.append(
                    ExportFile(
                        storage_path=uploaded.storage_path,
                        original_filename=uploaded.original_filename,
                        mime_type=uploaded.mime_type,
                        size=uploaded.file_size,
                        is_free_text=uploaded.is_free_text,
                        knowledge_only=uploaded.knowledge_only,
                    )
                )
        return files, skipped

    def _export_urls(
        self, url_ids: list[UUID]
    ) -> tuple[list[ManifestUrl], list[ExportSkippedSelection]]:
        urls: list[ManifestUrl] = []
        skipped: list[ExportSkippedSelection] = []
        for url_id in url_ids:
            library_url = self.session.get(LibraryUrl, url_id)
            if library_url is None:
                skipped.append(
                    ExportSkippedSelection(
                        selection=SelectionService.build_url_selection(url_id),
                        reason=SkippedSelectionReason.URL_NOT_FOUND,
                    )
                )
            else:
                urls.append(
                    ManifestUrl(
                        url=library_url.url,
                        crawl_depth=library_url.crawl_depth,
                        max_pages=library_url.max_pages,
                    )
                )
        return urls, skipped

    def _export_courses(
        self, courses: list[tuple[DataSource, str]]
    ) -> list[ExportMoodleCourse]:
        exported: list[ExportMoodleCourse] = []
        for datasource, course_id in courses:
            course = self._moodle_course(datasource, course_id)
            if (
                course is None
                or course.content_last_sync is None
                or datasource.moodle_config is None
            ):
                raise ValueError(
                    f"Course {course_id} of datasource {datasource.id} cannot be "
                    "exported; blocked courses must be refused before the message "
                    "is built"
                )
            exported.append(
                ExportMoodleCourse(
                    datasource_id=datasource.id,
                    owner_id=datasource.owner_id,
                    moodle_domain=datasource.moodle_config.domain,
                    course_id=course_id,
                    course_name=course.moodle_course_name,
                    last_synced_at=course.content_last_sync,
                )
            )
        return exported

    async def start_export(self, chatbot: Chatbot) -> StartExportResult:
        """Start an export unless one is running or a course blocks it.

        Serialized per chatbot by an advisory lock, so two requests cannot
        both start one. A publish failure fails the job.
        """
        async with uuid_advisory_lock(
            self.session, chatbot.id, f"export of chatbot {chatbot.id}"
        ):
            running = self.running_export(chatbot)
            if running is not None:
                CHATBOT_ARCHIVE_EXPORTS.labels(
                    outcome=EXPORT_OUTCOME_BLOCKED_RUNNING
                ).inc()
                return ExportAlreadyRunning(job_id=running.id)

            blocked = self.blocked_courses(chatbot)
            if blocked:
                CHATBOT_ARCHIVE_EXPORTS.labels(
                    outcome=EXPORT_OUTCOME_BLOCKED_NEVER_SYNCED
                ).inc()
                return ExportBlocked(courses=blocked)

            return await self._create_and_publish(chatbot)

    async def _create_and_publish(self, chatbot: Chatbot) -> StartExportResult:
        job_repo = JobRepository(self.session)
        job = job_repo.create_job(job_type=JobType.EXPORT, user_id=chatbot.owner_id)
        params = ExportJobParams(
            chatbot_id=chatbot.id,
            archive_key=get_export_path(chatbot.owner_id, job.id),
            archive_name=archive_name(chatbot.name, datetime.now(UTC)),
        )
        job.input_params = params.model_dump_json()
        self.session.commit()

        try:
            message = self.build_export_message(chatbot, job.id, params.archive_key)
        except Exception as e:
            job_repo.fail_job(job.id, error_message=f"Failed to build export: {e}")
            CHATBOT_ARCHIVE_EXPORTS.labels(outcome=EXPORT_OUTCOME_FAILED).inc()
            raise

        try:
            await self.broker.publish(
                message.model_dump_json(), routing_key=EXPORT_QUEUE
            )
        except Exception as e:
            logger.error(
                "Failed to publish export job",
                extra={
                    "job_id": str(job.id),
                    "chatbot_id": str(chatbot.id),
                    "error": str(e),
                },
            )
            job_repo.fail_job(job.id, error_message=f"Failed to publish job: {e}")
            CHATBOT_ARCHIVE_EXPORTS.labels(outcome=EXPORT_OUTCOME_FAILED).inc()
            return ExportPublishFailed(job_id=job.id)

        logger.info(
            "Published export job",
            extra={"job_id": str(job.id), "chatbot_id": str(chatbot.id)},
        )
        return ExportStarted(job_id=job.id)


def sweep_expired_export_archives(
    session: Session, storage: StorageManager, now: datetime
) -> int:
    """Delete the archives of export jobs that ended EXPORT_RETENTION_HOURS
    ago, and record the deletion on the job. Returns how many were deleted.

    A delete that storage does not confirm is logged and retried on the
    next run.
    """
    retention_hours = settings.EXPORT_RETENTION_HOURS
    if retention_hours <= 0:
        return 0

    cutoff = now - timedelta(hours=retention_hours)
    statement = select(Job).where(
        Job.job_type == JobType.EXPORT.value,
        col(Job.status).in_(_TERMINAL_STATUSES),
        func.coalesce(Job.completed_at, Job.progress_updated_at, Job.created_at)
        < cutoff,
    )
    deleted = 0
    for job in session.exec(statement):
        summary = export_summary(job)
        if summary.archive_deleted_at is not None:
            continue
        archive_key = export_params(job).archive_key
        if not storage.delete_file(archive_key):
            logger.warning(
                "Export archive delete not confirmed, retrying next run",
                extra={"job_id": str(job.id), "archive_key": archive_key},
            )
            continue
        summary.archive_deleted_at = now
        job.result_summary = summary.model_dump_json()
        session.commit()
        deleted += 1
    return deleted
