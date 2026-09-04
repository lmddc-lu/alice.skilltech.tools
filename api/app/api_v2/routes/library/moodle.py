"""Library Moodle-connection endpoints.

A connection is a MOODLE datasource owned by the user (URL + token).
Chatbots link a connection and select courses from it.

- ``GET    /library/moodle``: list the user's connections
- ``POST   /library/moodle``: create a connection and start its course sync
- ``PATCH  /library/moodle/{id}``: rename or rotate the token
- ``POST   /library/moodle/{id}/sync``: refresh the connection and the chatbots using it
- ``GET    /library/moodle/{id}/courses``: courses known on the connection (cached)
- ``POST   /library/moodle/{id}/courses/refresh``: re-fetch courses from Moodle
- ``DELETE /library/moodle/{id}``: delete a connection (blocked while linked)
"""

import json
import logging
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlmodel import select

from app.api_v2.deps import (
    DatasourceServiceDep,
    MoodleServiceDep,
    SessionDep,
    UserDep,
)
from app.core.broker import broker
from app.models.enums import SourceType, UserRole
from app.models.schemas import DataSourceCreate, MoodleConfigCreate
from app.models.tables import DataSource, MoodleCourse
from app.services.indexing_service import IndexingService
from app.services.library_service import LibraryService

from .linked_sync import sync_linked_chatbots
from .router import router
from .schemas import (
    LibraryCourseInfo,
    LibraryCoursesResponse,
    LinkedChatbotInfo,
    LinkedChatbotsSync,
    MoodleConnectionCreate,
    MoodleConnectionCreateResponse,
    MoodleConnectionInfo,
    MoodleConnectionsResponse,
    MoodleConnectionUpdate,
)

logger = logging.getLogger(__name__)


def _build_connection_info(
    library: LibraryService, datasource: DataSource
) -> MoodleConnectionInfo:
    config = datasource.moodle_config
    linked_chatbots = library.get_chatbots_linking_datasource(datasource.id)
    return MoodleConnectionInfo(
        id=datasource.id,
        name=datasource.name,
        domain=config.domain if config else "",
        sync_status=datasource.sync_status,
        last_sync=datasource.last_sync,
        last_sync_error=datasource.last_sync_error,
        course_count=len(config.moodle_courses) if config else 0,
        linked_chatbots=[
            LinkedChatbotInfo(id=chatbot.id, name=chatbot.name)
            for chatbot in linked_chatbots
        ],
    )


def _build_course_info(course: MoodleCourse) -> LibraryCourseInfo:
    try:
        course_data = (
            json.loads(course.moodle_course_files) if course.moodle_course_files else {}
        )
        metadata = course_data.get("metadata", {})
    except json.JSONDecodeError:
        metadata = {}

    return LibraryCourseInfo(
        course_id=course.moodle_course_id,
        course_name=course.moodle_course_name,
        selection_key=metadata.get(
            "selection_key", f"course:{course.moodle_course_id}"
        ),
        total_sections=course.total_sections,
        total_activities=course.total_activities,
        total_files=metadata.get("total_files", 0),
        metadata_synced=course.metadata_last_sync is not None,
        last_metadata_sync=course.metadata_last_sync.isoformat()
        if course.metadata_last_sync
        else None,
    )


@router.get("/library/moodle")
def list_moodle_connections(
    session: SessionDep,
    user: UserDep,
) -> MoodleConnectionsResponse:
    """List the user's Moodle connections with their linked chatbots."""
    library = LibraryService(session)
    datasources = session.exec(
        select(DataSource)
        .where(DataSource.owner_id == user.id)
        .where(DataSource.source_type == SourceType.MOODLE)
    ).all()

    connections = [_build_connection_info(library, ds) for ds in datasources]
    connections.sort(key=lambda c: c.name.lower())
    return MoodleConnectionsResponse(
        connections=connections, total_connections=len(connections)
    )


@router.post("/library/moodle")
async def create_moodle_connection(
    body: MoodleConnectionCreate,
    session: SessionDep,
    user: UserDep,
    moodle_service: MoodleServiceDep,
    datasource_service: DatasourceServiceDep,
) -> MoodleConnectionCreateResponse:
    """Create a Moodle connection after verifying it, then start its course sync."""
    result = moodle_service.test_connection(
        body.moodle_url,
        body.token,
        allow_private_networks=user.role == UserRole.ADMIN,
    )
    if not result.success:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "Moodle connection verification failed",
                "error": result.error,
                "error_code": result.error_code,
            },
        )

    datasource = await datasource_service.create_datasource(
        DataSourceCreate(
            name=body.name,
            source_type=SourceType.MOODLE,
            moodle_config=MoodleConfigCreate(
                domain=body.moodle_url.rstrip("/"), token=body.token
            ),
            nextcloud_config=None,
        ),
        user,
    )
    logger.info(
        "Created Moodle connection",
        extra={"datasource_id": str(datasource.id), "user_id": str(user.id)},
    )

    sync_started = True
    sync_error: str | None = None
    try:
        await IndexingService(broker).trigger_metadata_sync(
            session=session,
            datasource_id=datasource.id,
            user=user,
            force=True,
        )
    except Exception as e:
        # the connection is created; the user can retry the sync explicitly
        sync_started = False
        sync_error = str(e)
        logger.error(
            "Failed to start metadata sync for new Moodle connection",
            extra={"datasource_id": str(datasource.id), "error": str(e)},
        )

    library = LibraryService(session)
    db_datasource = library.get_owned_datasource(user, datasource.id, SourceType.MOODLE)
    return MoodleConnectionCreateResponse(
        connection=_build_connection_info(library, db_datasource),
        sync_started=sync_started,
        sync_error=sync_error,
    )


@router.patch("/library/moodle/{datasource_id}")
def update_moodle_connection(
    datasource_id: UUID,
    body: MoodleConnectionUpdate,
    session: SessionDep,
    user: UserDep,
    moodle_service: MoodleServiceDep,
) -> MoodleConnectionInfo:
    """Rename a connection or rotate its token."""
    library = LibraryService(session)
    datasource = library.get_owned_datasource(user, datasource_id, SourceType.MOODLE)

    if body.name is None and body.token is None:
        raise HTTPException(status_code=400, detail="No fields provided for update")

    if body.token is not None:
        config = datasource.moodle_config
        if config is None:
            raise HTTPException(
                status_code=500,
                detail=f"Moodle connection {datasource_id} has no configuration",
            )
        result = moodle_service.test_connection(
            config.domain,
            body.token,
            allow_private_networks=user.role == UserRole.ADMIN,
        )
        if not result.success:
            raise HTTPException(
                status_code=400,
                detail={
                    "message": "Moodle connection verification failed",
                    "error": result.error,
                    "error_code": result.error_code,
                },
            )
        config.token = body.token

    if body.name is not None:
        datasource.name = body.name

    session.commit()
    session.refresh(datasource)
    return _build_connection_info(library, datasource)


@router.post("/library/moodle/{datasource_id}/sync")
async def sync_moodle_connection(
    datasource_id: UUID,
    session: SessionDep,
    user: UserDep,
) -> LinkedChatbotsSync:
    """Refresh the connection and every chatbot that uses it.

    Each chatbot sync refreshes the connection before indexing. A
    connection no chatbot uses only refreshes its course metadata.
    """
    library = LibraryService(session)
    library.get_owned_datasource(user, datasource_id, SourceType.MOODLE)

    chatbots = library.get_chatbots_linking_datasource(datasource_id)
    if chatbots:
        return await sync_linked_chatbots(session, user, chatbots)

    await IndexingService(broker).trigger_metadata_sync(
        session=session,
        datasource_id=datasource_id,
        user=user,
        force=True,
    )
    return LinkedChatbotsSync(chatbots_syncing=[], sync_errors=[])


def _build_courses_response(datasource: DataSource) -> LibraryCoursesResponse:
    config = datasource.moodle_config
    courses = (
        [_build_course_info(course) for course in config.moodle_courses]
        if config
        else []
    )
    courses.sort(key=lambda c: c.course_name.lower())
    return LibraryCoursesResponse(
        datasource_id=datasource.id,
        courses=courses,
        total_courses=len(courses),
    )


@router.get("/library/moodle/{datasource_id}/courses")
def list_moodle_connection_courses(
    datasource_id: UUID,
    session: SessionDep,
    user: UserDep,
) -> LibraryCoursesResponse:
    """Courses known on the connection, served from the synced metadata."""
    library = LibraryService(session)
    datasource = library.get_owned_datasource(user, datasource_id, SourceType.MOODLE)
    return _build_courses_response(datasource)


@router.post("/library/moodle/{datasource_id}/courses/refresh")
def refresh_moodle_connection_courses(
    datasource_id: UUID,
    session: SessionDep,
    user: UserDep,
    moodle_service: MoodleServiceDep,
) -> LibraryCoursesResponse:
    """Re-fetch the course list from Moodle and return the refreshed courses."""
    library = LibraryService(session)
    datasource = library.get_owned_datasource(user, datasource_id, SourceType.MOODLE)

    moodle_service.refresh_datasource_courses(session, datasource_id)
    session.refresh(datasource)
    return _build_courses_response(datasource)


@router.delete("/library/moodle/{datasource_id}")
async def delete_moodle_connection(
    datasource_id: UUID,
    session: SessionDep,
    user: UserDep,
    datasource_service: DatasourceServiceDep,
) -> dict[str, Any]:
    """Delete a Moodle connection. Refused while any chatbot still links it."""
    library = LibraryService(session)
    library.get_owned_datasource(user, datasource_id, SourceType.MOODLE)

    linked_chatbots = library.get_chatbots_linking_datasource(datasource_id)
    if linked_chatbots:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Cannot delete Moodle connection. It is used by chatbots.",
                "linked_chatbots": [chatbot.name for chatbot in linked_chatbots],
                "chatbot_count": len(linked_chatbots),
                "suggestion": "Unlink the connection from those chatbots first.",
            },
        )

    await datasource_service.delete_datasource(datasource_id, user)
    return {
        "message": "Moodle connection deleted successfully",
        "datasource_id": str(datasource_id),
    }
