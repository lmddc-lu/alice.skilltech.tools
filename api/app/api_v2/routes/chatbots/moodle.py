"""Moodle-specific chatbot read endpoints: linked courses and content lookup.

Course selection is managed via ``PUT /chatbots/{id}/sources``.
"""

import logging
from typing import Any
from uuid import UUID

from fastapi import HTTPException, Query

from app.api_v2.deps import ChatbotServiceDep, UserDep
from app.models.schemas import (
    ChatbotMoodleCoursesResponse,
    MoodleCourseStructureResponse,
)
from app.services.access_service import AccessService
from app.services.rag_service import get_file_parsed_content

from .router import router

logger = logging.getLogger(__name__)


@router.get("/chatbots/{chatbot_id}/moodle-courses")
def get_chatbot_moodle_courses(
    chatbot_id: str,
    user: UserDep,
    chatbot_service: ChatbotServiceDep,
) -> ChatbotMoodleCoursesResponse:
    """Get Moodle courses linked to the chatbot, separated into linked and available.

    Served from the synced course metadata; refreshing from Moodle is done via
    ``POST /library/moodle/{id}/courses/refresh`` on the owning connection.
    """
    chatbot = chatbot_service.get_chatbot(chatbot_id)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)

    kb_links = chatbot_service.get_knowledge_base_links(chatbot.knowledge_base_id)
    moodle_datasource_ids = chatbot_service.get_moodle_datasource_ids(kb_links)
    linked_course_ids = chatbot_service.get_linked_course_ids(kb_links)

    if not moodle_datasource_ids:
        return ChatbotMoodleCoursesResponse(
            chatbot_id=str(chatbot.id),
            chatbot_name=chatbot.name,
            knowledge_base_id=str(chatbot.knowledge_base_id),
            linked_moodle_datasources=[],
            linked_courses=[],
            available_courses=[],
            total_linked=0,
            total_available=0,
            total_courses=0,
            message="No Moodle datasources linked to this chatbot",
        )

    return chatbot_service.build_moodle_courses_response(
        chatbot, moodle_datasource_ids, linked_course_ids
    )


@router.get("/chatbots/{chatbot_id}/moodle-courses/{course_id}/structure")
def get_moodle_course_structure(
    chatbot_id: str,
    course_id: str,
    user: UserDep,
    chatbot_service: ChatbotServiceDep,
) -> MoodleCourseStructureResponse:
    """Get the hierarchical structure of a Moodle course (sections, activities, files)."""
    try:
        chatbot_uuid = UUID(chatbot_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid chatbot ID format")

    chatbot = chatbot_service.get_chatbot(chatbot_uuid)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)

    result = chatbot_service.get_course_structure(chatbot, course_id)
    if not result:
        raise HTTPException(status_code=404, detail="Course not found in this chatbot")

    return result


@router.get("/chatbots/{chatbot_id}/moodle-content/{course_id}/parsed")
async def get_moodle_parsed_content(
    chatbot_id: str,
    course_id: str,
    user: UserDep,
    chatbot_service: ChatbotServiceDep,
    activity_id: str | None = Query(default=None),
    file_id: str | None = Query(default=None),
    section_id: str | None = Query(default=None),
    entry_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Return parsed text of a Moodle activity or file from the vector store.

    Constructs the deterministic file_id used during indexing:
    - activity text: moodle_activity_{course_id}_{activity_id}
    - attached file: moodle_file_{course_id}_{activity_id}_{file_id}
    - section text: moodle_section_{course_id}_{section_id}
    - glossary entry: moodle_glossary_{course_id}_{activity_id}_{entry_id}
    """
    try:
        chatbot_uuid = UUID(chatbot_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid chatbot ID format")

    chatbot = chatbot_service.get_chatbot(chatbot_uuid)
    if not chatbot:
        raise HTTPException(status_code=404, detail="Chatbot not found")

    AccessService.verify_ownership(chatbot, user)

    if not chatbot_service.course_belongs_to_chatbot(chatbot, course_id):
        raise HTTPException(status_code=404, detail="Course not found in this chatbot")

    # must match the file_id the worker assigns during indexing
    lookup_file_id = None
    if file_id and activity_id:
        lookup_file_id = f"moodle_file_{course_id}_{activity_id}_{file_id}"
    elif entry_id and activity_id:
        lookup_file_id = f"moodle_glossary_{course_id}_{activity_id}_{entry_id}"
    elif activity_id:
        lookup_file_id = f"moodle_activity_{course_id}_{activity_id}"
    elif section_id:
        lookup_file_id = f"moodle_section_{course_id}_{section_id}"
    else:
        raise HTTPException(
            status_code=400,
            detail=(
                "One of activity_id, file_id+activity_id, "
                "entry_id+activity_id, or section_id is required"
            ),
        )

    index_name = str(chatbot.knowledge_base_id)

    logger.debug(
        "Moodle parsed content lookup: index=%s, file_id=%s",
        index_name,
        lookup_file_id,
    )

    result = await get_file_parsed_content(
        index_name=index_name,
        file_name="",
        file_id=lookup_file_id,
    )

    return result
