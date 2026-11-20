"""High-level chatbot operations."""

import json
import logging
import re
from typing import Any
from uuid import UUID

from pydantic import TypeAdapter
from sqlmodel import Session, select

from app.core.config import settings
from app.core.storage import (
    StorageManager,
    build_chatbot_avatar_url,
    build_chatbot_header_logo_url,
)
from app.models.enums import (
    ChatbotAccessLevel,
    ChatbotPersonaType,
    InterfaceLanguage,
    KnowledgeBaseStatus,
    ReindexFrequency,
    SourceType,
    SourceTypeName,
    SyncErrorCode,
)
from app.models.schemas import (
    ChatbotBranding,
    ChatbotMoodleCourseInfo,
    ChatbotMoodleCoursesResponse,
    DetailedChatbotResponse,
    MoodleCourseActivityDetail,
    MoodleCourseFileDetail,
    MoodleCourseSectionDetail,
    MoodleCourseStructureResponse,
    MoodleGlossaryEntryDetail,
    ReindexSchedule,
)
from app.models.tables import (
    Chatbot,
    ChatbotBase,
    ChatbotFields,
    DataSource,
    KnowledgeBaseDatasourceLink,
    MoodleCourse,
    MoodleDataSourceConfig,
    UploadedFile,
    User,
)
from app.repositories.chatbot import ChatbotRepository
from app.repositories.knowledge_base import KnowledgeBaseRepository
from app.services.index_manifest import upgrade_available
from app.services.knowledgebase_service import KnowledgebaseService
from app.services.selection_service import SelectionService

logger = logging.getLogger(__name__)

_PROMPT_SUGGESTIONS_ADAPTER = TypeAdapter(dict[InterfaceLanguage, list[str]])
_OPENING_QUESTION_ADAPTER = TypeAdapter(dict[InterfaceLanguage, str])


def parse_prompt_suggestions(raw: str | None) -> dict[InterfaceLanguage, list[str]]:
    """Decode the per-language prompt suggestions stored as JSON on a chatbot
    or a supervised session."""
    if raw is None:
        return {}
    return _PROMPT_SUGGESTIONS_ADAPTER.validate_json(raw)


def dump_prompt_suggestions(suggestions: dict[InterfaceLanguage, list[str]]) -> str:
    """Encode per-language prompt suggestions for storage. Languages with an
    empty list are left out, so a missing language is the one way to say
    "none in that language"."""
    return json.dumps({lang: items for lang, items in suggestions.items() if items})


def parse_opening_question(raw: str | None) -> dict[InterfaceLanguage, str]:
    """Decode the per-language opening question stored as JSON on a chatbot
    or a supervised session."""
    if raw is None:
        return {}
    return _OPENING_QUESTION_ADAPTER.validate_json(raw)


def dump_opening_question(questions: dict[InterfaceLanguage, str]) -> str:
    """Encode a per-language opening question for storage."""
    return json.dumps(questions)


def build_chatbot_branding(chatbot: Chatbot) -> ChatbotBranding:
    """Read a chatbot's branding columns into the API model."""
    return ChatbotBranding(
        avatar_url=build_chatbot_avatar_url(chatbot.id, chatbot.avatar_storage_path),
        accent_color=chatbot.accent_color,
        header_color=chatbot.header_color,
        header_logo_url=build_chatbot_header_logo_url(
            chatbot.id, chatbot.header_logo_storage_path
        ),
    )


def build_reindex_schedule(chatbot: Chatbot) -> ReindexSchedule:
    """Read a chatbot's reindex schedule columns into the API model."""
    return ReindexSchedule(
        enabled=chatbot.reindex_schedule_enabled,
        frequency=(
            ReindexFrequency(chatbot.reindex_schedule_frequency)
            if chatbot.reindex_schedule_frequency
            else None
        ),
        day_of_week=chatbot.reindex_schedule_day_of_week,
        day_of_month=chatbot.reindex_schedule_day_of_month,
        hour=chatbot.reindex_schedule_hour,
        minute=chatbot.reindex_schedule_minute,
    )


class ChatbotService:
    """High-level chatbot operations and response building."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.chatbot_repo = ChatbotRepository(session)

    def get_chatbot(self, chatbot_id: UUID) -> Chatbot | None:
        return self.chatbot_repo.get(chatbot_id)

    def create_chatbot_with_knowledge_base(
        self, user: User, fields: ChatbotFields
    ) -> Chatbot:
        """Create an empty knowledge base and a chatbot on it owned by
        ``user``, with every value of ``fields``. When the chatbot cannot be
        created, the knowledge base is deleted and the error re-raised."""
        knowledge_base = KnowledgeBaseRepository(self.session).create_knowledge_base(
            name=f"KB: {fields.name}",
            description=f"Automatically created for chatbot: {fields.name}",
            user_id=user.id,
        )
        logger.info(
            "Created knowledge base for new chatbot",
            extra={
                "knowledge_base_id": str(knowledge_base.id),
                "chatbot_name": fields.name,
            },
        )

        try:
            chatbot = self.chatbot_repo.create_chatbot(
                chatbot=ChatbotBase(
                    **fields.model_dump(), knowledge_base_id=knowledge_base.id
                ),
                owner_id=user.id,
            )
        except Exception:
            # the knowledge base is new and unlinked: remove it with the
            # failed chatbot, so the caller has nothing to clean up
            self.session.rollback()
            KnowledgeBaseRepository(self.session).delete(knowledge_base.id)
            logger.warning(
                "Chatbot creation failed, deleted its knowledge base",
                extra={"knowledge_base_id": str(knowledge_base.id)},
            )
            raise
        logger.info(
            "Created chatbot",
            extra={"chatbot_id": str(chatbot.id), "chatbot_name": chatbot.name},
        )
        return chatbot

    def delete_chatbot(self, chatbot: Chatbot, user: User) -> None:
        """Delete a chatbot, its sessions, branding images and knowledge base.

        Library datasources and files survive. Failures to delete branding
        objects or to clean up the knowledge base are logged and do not
        stop the deletion.
        """
        # imported here: scheduler_service imports the supervised services,
        # which import this module
        from app.services.scheduler_service import scheduler_service

        chatbot_id = chatbot.id
        branding_paths = [
            path
            for path in (chatbot.avatar_storage_path, chatbot.header_logo_storage_path)
            if path
        ]
        kb_id = chatbot.knowledge_base_id
        scheduler_service.unschedule_chatbot_reindex(chatbot_id)
        # Chatbot.knowledge_base_id has a RESTRICT FK on KnowledgeBase, so the
        # chatbot row must be deleted before the KB
        self.chatbot_repo.delete_with_sessions(chatbot_id)

        storage = StorageManager()
        for path in branding_paths:
            try:
                storage.delete_file(path)
            except Exception as e:
                logger.warning(
                    "Failed to delete chatbot branding image",
                    extra={
                        "chatbot_id": str(chatbot_id),
                        "storage_path": path,
                        "error": str(e),
                    },
                )

        try:
            kb_result = KnowledgebaseService(
                self.session
            ).delete_knowledgebase_with_validation(kb_id=str(kb_id), user=user)
            if kb_result.get("vector_index_error"):
                logger.warning(
                    f"Vector index cleanup warning for KB {kb_id}: "
                    f"{kb_result['vector_index_error']}"
                )
            if kb_result.get("s3_errors"):
                logger.warning(
                    f"S3 cleanup errors for KB {kb_id}: {kb_result['s3_errors']}"
                )
            logger.info(f"Deleted chatbot {chatbot_id} and its knowledge base {kb_id}")
        except Exception as e:
            logger.error(f"Chatbot deleted but KB cleanup failed: {str(e)}")

    def get_knowledge_base_links(
        self, knowledge_base_id: UUID
    ) -> list[KnowledgeBaseDatasourceLink]:
        return list(
            self.session.exec(
                select(KnowledgeBaseDatasourceLink).where(
                    KnowledgeBaseDatasourceLink.knowledge_base_id == knowledge_base_id
                )
            ).all()
        )

    def build_detailed_response(self, chatbot: Chatbot) -> DetailedChatbotResponse:
        """Build the owner view of a chatbot."""
        kb = chatbot.knowledge_base
        return DetailedChatbotResponse(
            id=chatbot.id,
            name=chatbot.name,
            description=chatbot.description,
            persona_type=ChatbotPersonaType(chatbot.persona_type),
            custom_persona=chatbot.custom_persona,
            updated_at=chatbot.updated_at,
            enabled=chatbot.enabled,
            access_level=ChatbotAccessLevel(chatbot.access_level),
            api_enabled=chatbot.api_enabled,
            api_token=chatbot.token,
            cite_sources=chatbot.cite_sources,
            force_ocr=chatbot.force_ocr,
            persist_session=chatbot.persist_session,
            pii_filter_enabled=chatbot.pii_filter_enabled,
            status=KnowledgeBaseStatus(kb.status),
            last_sync=kb.last_sync,
            # surfaced inline on the edit page so the owner can self-diagnose a
            # failed sync (e.g. a Moodle token without download permission)
            last_sync_error=(
                SyncErrorCode(kb.last_sync_error) if kb.last_sync_error else None
            ),
            index_upgrade_available=upgrade_available(kb.index_manifest),
            chatbot_url=f"{settings.FRONTEND_HOST}/chat/{chatbot.id}",
            prompt_suggestions=parse_prompt_suggestions(chatbot.prompt_suggestions),
            opening_question=parse_opening_question(chatbot.opening_question),
            datasource_types=self._get_datasource_types(chatbot.knowledge_base_id),
            branding=build_chatbot_branding(chatbot),
            reindex_schedule=build_reindex_schedule(chatbot),
            chat_request_count=chatbot.chat_request_count,
        )

    def build_moodle_courses_response(
        self,
        chatbot: Chatbot,
        moodle_datasource_ids: list[UUID],
        linked_course_ids: set[str],
    ) -> ChatbotMoodleCoursesResponse:
        """Public wrapper around _build_moodle_courses_response for route use."""
        return self._build_moodle_courses_response(
            chatbot, moodle_datasource_ids, linked_course_ids
        )

    def get_moodle_datasource_ids(
        self, kb_links: list[KnowledgeBaseDatasourceLink]
    ) -> list[UUID]:
        moodle_ids = []
        for link in kb_links:
            datasource = self.session.get(DataSource, link.datasource_id)
            if datasource and datasource.source_type == SourceType.MOODLE:
                moodle_ids.append(link.datasource_id)
        return moodle_ids

    def get_linked_course_ids(
        self, kb_links: list[KnowledgeBaseDatasourceLink]
    ) -> set[str]:
        linked_ids = set()
        for link in kb_links:
            datasource = self.session.get(DataSource, link.datasource_id)
            if datasource and datasource.source_type == SourceType.MOODLE:
                selections = SelectionService.parse_selections(link.selection)
                linked_ids.update(SelectionService.extract_course_ids(selections))
        return linked_ids

    def _get_datasource_types(self, knowledge_base_id: UUID) -> list[SourceTypeName]:
        """Kinds of the KB's links that carry a non-empty selection."""
        types: set[SourceTypeName] = set()
        for link in self.get_knowledge_base_links(knowledge_base_id):
            if not SelectionService.parse_selections(link.selection):
                continue
            datasource = self.session.get(DataSource, link.datasource_id)
            if datasource is None:
                continue
            try:
                types.add(SourceTypeName(SourceType(datasource.source_type).name))
            except ValueError:
                # a datasource of a source type this build no longer knows
                # can still be linked; it has no name to report
                logger.warning(
                    "Skipping unknown datasource source_type",
                    extra={
                        "datasource_id": str(datasource.id),
                        "source_type": datasource.source_type,
                    },
                )
        return sorted(types)

    def _build_file_infos(self, selections: list[str]) -> list[dict[str, Any]]:
        files = []
        file_ids = SelectionService.extract_file_ids(selections)

        for file_id in file_ids:
            uploaded_file = self.session.get(UploadedFile, file_id)
            if uploaded_file:
                files.append(
                    {
                        "id": str(uploaded_file.id),
                        "filename": uploaded_file.original_filename,
                        "size": uploaded_file.file_size,
                        "mime_type": uploaded_file.mime_type,
                        "upload_date": uploaded_file.upload_date.isoformat(),
                        "status": uploaded_file.status.value
                        if hasattr(uploaded_file.status, "value")
                        else str(uploaded_file.status),
                    }
                )
        return files

    def _build_moodle_courses_response(
        self,
        chatbot: Chatbot,
        moodle_datasource_ids: list[UUID],
        linked_course_ids: set[str],
    ) -> ChatbotMoodleCoursesResponse:
        linked_courses = []
        available_courses = []

        for datasource_id in moodle_datasource_ids:
            datasource = self.session.get(DataSource, datasource_id)
            if not datasource or not datasource.moodle_config:
                continue

            moodle_config = datasource.moodle_config

            for course in moodle_config.moodle_courses:
                course_info = self._build_course_info(course, datasource, moodle_config)

                if course.moodle_course_id in linked_course_ids:
                    linked_courses.append(course_info)
                else:
                    available_courses.append(course_info)

        linked_courses.sort(key=lambda x: x.course_name)
        available_courses.sort(key=lambda x: x.course_name)

        return ChatbotMoodleCoursesResponse(
            chatbot_id=str(chatbot.id),
            chatbot_name=chatbot.name,
            knowledge_base_id=str(chatbot.knowledge_base_id),
            linked_moodle_datasources=[str(ds_id) for ds_id in moodle_datasource_ids],
            linked_courses=linked_courses,
            available_courses=available_courses,
            total_linked=len(linked_courses),
            total_available=len(available_courses),
            total_courses=len(linked_courses) + len(available_courses),
        )

    def _build_course_info(
        self,
        course: MoodleCourse,
        datasource: DataSource,
        moodle_config: MoodleDataSourceConfig,
    ) -> ChatbotMoodleCourseInfo:
        try:
            course_data = (
                json.loads(course.moodle_course_files)
                if course.moodle_course_files
                else {}
            )
            metadata = course_data.get("metadata", {})
        except json.JSONDecodeError:
            metadata = {}

        return ChatbotMoodleCourseInfo(
            course_id=course.moodle_course_id,
            course_name=course.moodle_course_name,
            shortname=None,
            description=metadata.get("description"),
            category=metadata.get("category"),
            course_url=None,
            datasource_id=str(datasource.id),
            datasource_name=datasource.name,
            moodle_domain=moodle_config.domain,
            total_sections=course.total_sections,
            total_activities=course.total_activities,
            selection_key=metadata.get(
                "selection_key", f"course:{course.moodle_course_id}"
            ),
            metadata_synced=course.metadata_last_sync is not None,
            last_metadata_sync=course.metadata_last_sync.isoformat()
            if course.metadata_last_sync
            else None,
            total_files=metadata.get("total_files", 0),
        )

    def course_belongs_to_chatbot(self, chatbot: Chatbot, course_id: str) -> bool:
        """True if the Moodle course is linked, without building the full structure."""
        kb_links = self.get_knowledge_base_links(chatbot.knowledge_base_id)
        for link in kb_links:
            datasource = self.session.get(DataSource, link.datasource_id)
            if not datasource or datasource.source_type != SourceType.MOODLE:
                continue
            if not datasource.moodle_config:
                continue
            for course in datasource.moodle_config.moodle_courses:
                if course.moodle_course_id == course_id:
                    return True
        return False

    def get_course_structure(
        self, chatbot: Chatbot, course_id: str
    ) -> MoodleCourseStructureResponse | None:
        """Hierarchical structure of a linked Moodle course."""
        kb_links = self.get_knowledge_base_links(chatbot.knowledge_base_id)

        for link in kb_links:
            datasource = self.session.get(DataSource, link.datasource_id)
            if not datasource or datasource.source_type != SourceType.MOODLE:
                continue
            if not datasource.moodle_config:
                continue

            for course in datasource.moodle_config.moodle_courses:
                if course.moodle_course_id != course_id:
                    continue

                course_data = {}
                if course.moodle_course_files:
                    try:
                        course_data = json.loads(course.moodle_course_files)
                    except json.JSONDecodeError:
                        pass

                structure = course_data.get("structure", {})
                sections = []

                for section_name, section_data in structure.items():
                    if section_name.startswith("_"):
                        continue
                    if not isinstance(section_data, dict):
                        continue

                    activities = []
                    for act_name, act_data in section_data.get(
                        "activities", {}
                    ).items():
                        files = [
                            MoodleCourseFileDetail(
                                id=f.get("id", ""),
                                filename=f.get("filename", ""),
                                filesize=f.get("filesize", 0),
                                mimetype=f.get("mimetype", ""),
                                selection_key=f.get("selection_key", ""),
                                download_url=f.get("download_url", ""),
                            )
                            for f in act_data.get("files", [])
                        ]
                        # glossary entries are indexed one document per entry
                        # and browsed individually, not via the activity itself
                        entries = [
                            MoodleGlossaryEntryDetail(
                                id=str(entry.get("id", "")),
                                concept=entry.get("concept", ""),
                            )
                            for entry in act_data.get("entries", [])
                        ]
                        # mirrors the worker's 50-char threshold for text content
                        desc = act_data.get("description", "")
                        plain = re.sub(r"<[^>]+>", "", desc).strip()
                        activities.append(
                            MoodleCourseActivityDetail(
                                id=act_data.get("id", ""),
                                name=act_name,
                                type=act_data.get("type", "unknown"),
                                description=desc,
                                files=files,
                                entries=entries,
                                has_indexed_content=len(plain) >= 50 or len(files) > 0,
                            )
                        )

                    summary = section_data.get("summary", "")
                    summary_plain = re.sub(r"<[^>]+>", "", summary).strip()
                    sections.append(
                        MoodleCourseSectionDetail(
                            id=str(section_data.get("id", "")),
                            name=section_name,
                            section_number=section_data.get("section_number", 0),
                            summary=summary,
                            activities=activities,
                            has_indexed_content=len(summary_plain) >= 50,
                        )
                    )

                sections.sort(key=lambda s: s.section_number)

                return MoodleCourseStructureResponse(
                    course_id=course.moodle_course_id,
                    course_name=course.moodle_course_name,
                    sections=sections,
                )

        return None
