"""Tests for ``GET /chatbots/{id}/files`` and ``GET /chatbots/{id}/job-status``.

Both read the latest job of the chatbot's knowledge base: the files list
carries each file's last ingestion attempt, the job status its progress.
"""

from sqlmodel import Session

from app.api_v2.routes.chatbots.files import get_chatbot_files
from app.api_v2.routes.chatbots.jobs import get_chatbot_job_status
from app.models.enums import (
    JobFileErrorCode,
    JobFileState,
    JobStatus,
    JobType,
)
from app.models.tables import (
    Chatbot,
    Job,
    JobFile,
    KnowledgeBaseDatasourceLink,
    UploadedFile,
    User,
)
from app.services.chatbot_service import ChatbotService
from app.services.library_service import LibraryService
from app.services.selection_service import SelectionService
from app.tests.supervised_factories import make_chatbot


def _linked_file(db: Session, user: User, chatbot: Chatbot) -> UploadedFile:
    pool = LibraryService(db).get_or_create_file_pool(user)
    uploaded = UploadedFile(
        datasource_id=pool.id,
        original_filename="cours.pdf",
        stored_filename="cours.pdf",
        file_size=3,
        mime_type="application/pdf",
        file_hash="abc",
    )
    db.add(uploaded)
    db.commit()
    db.refresh(uploaded)
    db.add(
        KnowledgeBaseDatasourceLink(
            knowledge_base_id=chatbot.knowledge_base_id,
            datasource_id=pool.id,
            selection=SelectionService.serialize_selections(
                [SelectionService.build_file_selection(uploaded.id)]
            ),
        )
    )
    db.commit()
    return uploaded


def _failed_job(db: Session, user: User, chatbot: Chatbot, file_id: str) -> Job:
    job = Job(
        job_type=JobType.INGESTION,
        status=JobStatus.COMPLETED,
        user_id=user.id,
        knowledge_base_id=chatbot.knowledge_base_id,
        progress_current=1,
        progress_total=1,
    )
    db.add(job)
    db.commit()
    db.add(
        JobFile(
            job_id=job.id,
            external_file_id=file_id,
            filename="cours.pdf",
            state=JobFileState.FAILED,
            error_message="No text",
            error_code=JobFileErrorCode.EMPTY_CONTENT,
        )
    )
    db.commit()
    return job


def test_files_carry_their_last_ingestion_attempt(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)
    uploaded = _linked_file(db, test_user, chatbot)
    _failed_job(db, test_user, chatbot, str(uploaded.id))

    response = get_chatbot_files(chatbot.id, db, test_user, ChatbotService(db))

    [file] = response.files
    assert file.id == uploaded.id
    assert file.ingestion_state == JobFileState.FAILED
    assert file.ingestion_error_code == JobFileErrorCode.EMPTY_CONTENT


def test_job_status_of_the_latest_job(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)
    uploaded = _linked_file(db, test_user, chatbot)
    _failed_job(db, test_user, chatbot, str(uploaded.id))

    response = get_chatbot_job_status(chatbot.id, db, test_user)

    assert response.status == JobStatus.COMPLETED
    assert response.progress is not None
    assert response.progress.total == 1
    [job_file] = response.files
    assert job_file.state == JobFileState.FAILED


def test_job_status_without_a_job_is_empty(db: Session, test_user: User) -> None:
    chatbot = make_chatbot(db, test_user)

    response = get_chatbot_job_status(chatbot.id, db, test_user)

    assert response.status is None
    assert response.files == []
