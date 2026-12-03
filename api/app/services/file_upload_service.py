import hashlib
import io
import json
import logging
import mimetypes
import tempfile
import uuid
import zipfile
from typing import Any
from uuid import UUID

from fastapi import HTTPException, UploadFile
from sqlmodel import Session, select

from app.core.config import settings
from app.core.storage import StorageManager, get_library_file_path
from app.models.enums import (
    FileStatus,
    LibraryFileProblem,
    LibraryUploadErrorCode,
    SourceType,
)
from app.models.schemas import FileUploadRequest, UploadedFileResponse
from app.models.tables import DataSource, UploadedFile, User
from app.repositories.datasource import DataSourceRepository
from app.repositories.uploaded_file import UploadedFileRepository

logger = logging.getLogger(__name__)


# matched by extension because the indexing pipeline dispatches on it
# and browsers report unreliable mime types (H5P is just a zip, .md
# often comes as ""). Mirrors the docling-serve from_formats in the
# rag-pipeline DoclingServeConverter, the local CSV conversion, and
# the sync worker processors (H5P, SCORM and cmi5 zip). Mirrored by
# SUPPORTED_EXTENSIONS in sync/worker/src/core/file_formats.py, which fails
# Moodle files outside it; pinned by test_jobfilestate_contract.py.
LIBRARY_SUPPORTED_EXTENSIONS = frozenset(
    {
        ".pdf",
        # docling docx
        ".docx",
        ".dotx",
        ".docm",
        ".dotm",
        # docling pptx
        ".pptx",
        ".potx",
        ".ppsx",
        ".pptm",
        ".potm",
        ".ppsm",
        # docling xlsx
        ".xlsx",
        ".xlsm",
        ".xltx",
        ".xltm",
        # docling html
        ".html",
        ".htm",
        ".xhtml",
        # docling md
        ".md",
        ".markdown",
        ".txt",
        ".text",
        ".qmd",
        ".rmd",
        # docling asciidoc
        ".adoc",
        ".asciidoc",
        ".asc",
        # docling image
        ".png",
        ".jpg",
        ".jpeg",
        ".tif",
        ".tiff",
        ".bmp",
        ".webp",
        ".gif",
        ".csv",
        ".tex",
        ".h5p",
        ".zip",
    }
)

# largest library file, uploaded or typed as free text
LIBRARY_MAX_FILE_BYTES = 100 * 1024 * 1024

_SIZE_UNITS = ("B", "KB", "MB", "GB")


def format_bytes(size: int) -> str:
    """Size in binary units with at most one decimal: 10 B, 2.5 MB, 1 GB.

    A value that rounds to 1024 moves to the next unit, so 1 GB minus a
    few bytes reads 1 GB, not 1024 MB.
    """
    value = float(size)
    for unit in _SIZE_UNITS[:-1]:
        if round(value, 1) < 1024:
            return f"{round(value, 1):g} {unit}"
        value /= 1024
    return f"{round(value, 1):g} {_SIZE_UNITS[-1]}"


class LibraryUploadError(Exception):
    """An upload was refused for a reason the UI translates from ``code``;
    ``message`` is the English explanation for API clients and logs."""

    def __init__(self, code: LibraryUploadErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class FileUploadManager:
    """File uploads and processing with user-based paths."""

    def __init__(self) -> None:
        self.storage = StorageManager()

    def calculate_file_hash(self, file_content: bytes) -> str:
        return hashlib.sha256(file_content).hexdigest()

    def file_extension(self, filename: str) -> str:
        """Lowercased extension including the dot, or empty string."""
        if "." not in filename.rsplit("/", 1)[-1]:
            return ""
        return "." + filename.rsplit(".", 1)[-1].lower()

    def check_library_file(self, filename: str, size: int) -> LibraryFileProblem | None:
        """The library rule a file breaks, or None when it can be stored.

        Size is checked before type, so a file that breaks both reports
        its size.
        """
        if size > LIBRARY_MAX_FILE_BYTES:
            return LibraryFileProblem.FILE_TOO_LARGE
        if self.file_extension(filename) not in LIBRARY_SUPPORTED_EXTENSIONS:
            return LibraryFileProblem.UNSUPPORTED_TYPE
        return None

    def check_storage_limit(
        self, session: Session, datasource_id: UUID, added_bytes: int
    ) -> None:
        """Raise LibraryUploadError when adding ``added_bytes`` to the file
        pool would take it past LIBRARY_STORAGE_LIMIT_BYTES.

        Locks the pool row until the caller's next commit, so a concurrent
        upload waits and then counts the row this one creates. A negative
        ``added_bytes`` (a text entry made shorter) always passes.
        """
        session.exec(
            select(DataSource).where(DataSource.id == datasource_id).with_for_update()
        ).one()
        used = UploadedFileRepository(session).total_size(datasource_id)
        limit = settings.LIBRARY_STORAGE_LIMIT_BYTES
        if added_bytes > 0 and used + added_bytes > limit:
            free = max(limit - used, 0)
            raise LibraryUploadError(
                LibraryUploadErrorCode.STORAGE_LIMIT_REACHED,
                f"This needs {format_bytes(added_bytes)} but only "
                f"{format_bytes(free)} of your {format_bytes(limit)} library "
                "storage is free. Delete some files to add more.",
            )

    def validate_file(self, upload_file: UploadFile) -> tuple[bool, str]:
        if not upload_file.filename:
            return False, "Filename is required"

        # an upload of unknown size is checked by type only
        problem = self.check_library_file(upload_file.filename, upload_file.size or 0)
        if problem == LibraryFileProblem.FILE_TOO_LARGE:
            return False, "File size exceeds 100MB limit"
        if problem == LibraryFileProblem.UNSUPPORTED_TYPE:
            ext = self.file_extension(upload_file.filename)
            return False, f"Unsupported file type: {ext or 'no extension'}"

        return True, ""

    def is_course_package(self, file_content: bytes) -> bool:
        """A zip is only indexable as a SCORM, cmi5 or H5P package.

        Same root-manifest check as the sync worker ScormProcessor,
        Cmi5Processor and H5PProcessor, so a plain zip is refused here
        instead of failing later at indexing.
        """
        try:
            with zipfile.ZipFile(io.BytesIO(file_content)) as zf:
                names = set(zf.namelist())
        except zipfile.BadZipFile:
            return False

        return bool(names & {"imsmanifest.xml", "cmi5.xml", "h5p.json"})

    async def upload_file(
        self,
        session: Session,
        user: User,
        datasource_id: UUID,
        upload_file: UploadFile,
        upload_request: FileUploadRequest,
    ) -> UploadedFileResponse:
        """Upload and process a file. Storage path is {namespace}/users/{user_id}/library/{file_id}{ext}."""
        datasource_repo = DataSourceRepository(session)
        file_repo = UploadedFileRepository(session)

        datasource = datasource_repo.get(datasource_id)
        if not datasource:
            raise HTTPException(status_code=404, detail="Datasource not found")

        if datasource.source_type != SourceType.FILE:
            raise HTTPException(status_code=400, detail="Invalid file datasource")

        if datasource.owner_id != user.id:
            raise HTTPException(
                status_code=403,
                detail="You don't have permission to upload to this datasource",
            )

        is_valid, error_msg = self.validate_file(upload_file)
        if not is_valid:
            raise HTTPException(status_code=400, detail=error_msg)

        file_content = await upload_file.read()
        file_size = len(file_content)
        file_hash = self.calculate_file_hash(file_content)

        if not upload_file.filename:
            raise HTTPException(status_code=400, detail="Missing upload filename")

        is_zip = self.file_extension(upload_file.filename) == ".zip"
        if is_zip and not self.is_course_package(file_content):
            raise LibraryUploadError(
                LibraryUploadErrorCode.NOT_COURSE_PACKAGE,
                "Zip file is not a SCORM, cmi5 or H5P package: none of "
                "imsmanifest.xml, cmi5.xml or h5p.json is at its root",
            )

        mime_type = (
            upload_file.content_type
            or mimetypes.guess_type(upload_file.filename)[0]
            or "application/octet-stream"
        )

        # the object is named by the row id, so generate it up front
        file_id = uuid.uuid4()
        extension = self.file_extension(upload_file.filename)
        stored_filename = f"{file_id}{extension}"
        storage_path = get_library_file_path(
            user_id=user.id,
            file_id=file_id,
            extension=extension,
        )

        # the row create below commits, which releases the pool lock
        self.check_storage_limit(session, datasource_id, file_size)

        uploaded_file = None
        try:
            uploaded_file = file_repo.create(
                {
                    "id": file_id,
                    "datasource_id": datasource_id,
                    "original_filename": upload_file.filename,
                    "stored_filename": stored_filename,
                    "file_size": file_size,
                    "mime_type": mime_type,
                    "file_hash": file_hash,
                    "storage_path": storage_path,
                    "tags": json.dumps(upload_request.tags),
                    "status": FileStatus.UPLOADING,
                }
            )

            with tempfile.NamedTemporaryFile() as temp_file:
                temp_file.write(file_content)
                temp_file.flush()

                success = self.storage.upload_file(
                    local_path=temp_file.name,
                    storage_path=storage_path,
                    content_type=mime_type,
                )

                if not success:
                    raise Exception("Failed to upload file to storage")

            file_repo.update(uploaded_file, {"status": FileStatus.UPLOADED})

            logger.info(
                f"Successfully uploaded file: {upload_file.filename} to {storage_path}"
            )

            return self._convert_to_response(uploaded_file)

        except Exception as e:
            if uploaded_file:
                file_repo.update(
                    uploaded_file,
                    {"status": FileStatus.ERROR, "processing_error": str(e)},
                )
            logger.error(f"Error uploading file {upload_file.filename}: {e}")
            raise HTTPException(status_code=500, detail="File upload failed")

    def get_uploaded_files(
        self,
        session: Session,
        user: User,
        datasource_id: UUID,
        skip: int = 0,
        limit: int = 100,
    ) -> list[UploadedFileResponse]:
        """Uploaded files for a datasource. Ownership-checked."""
        datasource_repo = DataSourceRepository(session)
        file_repo = UploadedFileRepository(session)

        datasource = datasource_repo.get(datasource_id)
        if not datasource:
            raise HTTPException(status_code=404, detail="Datasource not found")

        if datasource.owner_id != user.id:
            raise HTTPException(
                status_code=403,
                detail="You don't have permission to access this datasource",
            )

        files = file_repo.get_by_datasource(datasource_id, skip=skip, limit=limit)
        return [self._convert_to_response(file) for file in files]

    def get_uploaded_file(
        self,
        session: Session,
        user: User,
        file_id: UUID,
    ) -> UploadedFileResponse:
        """One uploaded file. Ownership-checked."""
        file_repo = UploadedFileRepository(session)
        datasource_repo = DataSourceRepository(session)

        uploaded_file = file_repo.get(file_id)
        if not uploaded_file:
            raise HTTPException(status_code=404, detail="File not found")

        datasource = datasource_repo.get(uploaded_file.datasource_id)
        if not datasource or datasource.owner_id != user.id:
            raise HTTPException(
                status_code=403, detail="You don't have permission to access this file"
            )

        return self._convert_to_response(uploaded_file)

    def delete_uploaded_file(
        self,
        session: Session,
        user: User,
        file_id: UUID,
    ) -> bool:
        """Delete an uploaded file. Ownership-checked."""
        file_repo = UploadedFileRepository(session)
        datasource_repo = DataSourceRepository(session)

        uploaded_file = file_repo.get(file_id)
        if not uploaded_file:
            raise HTTPException(status_code=404, detail="File not found")

        datasource = datasource_repo.get(uploaded_file.datasource_id)
        if not datasource or datasource.owner_id != user.id:
            raise HTTPException(
                status_code=403, detail="You don't have permission to delete this file"
            )

        if not uploaded_file.storage_path:
            raise HTTPException(
                status_code=500,
                detail=f"UploadedFile {file_id} has no storage_path recorded",
            )

        try:
            self.storage.delete_file(uploaded_file.storage_path)

            file_repo.delete(file_id)

            logger.info(f"Deleted file: {uploaded_file.original_filename}")
            return True

        except Exception as e:
            logger.error(f"Error deleting file {file_id}: {e}")
            raise HTTPException(status_code=500, detail="File deletion failed")

    def get_file_selections(
        self,
        session: Session,
        user: User,
        datasource_id: UUID,
    ) -> dict[str, Any]:
        """File selections for KB integration."""
        file_repo = UploadedFileRepository(session)
        datasource_repo = DataSourceRepository(session)

        datasource = datasource_repo.get(datasource_id)
        if not datasource:
            raise HTTPException(status_code=404, detail="Datasource not found")

        if datasource.owner_id != user.id:
            raise HTTPException(
                status_code=403,
                detail="You don't have permission to access this datasource",
            )

        files = file_repo.get_uploaded_and_processed(datasource_id)

        file_list = []
        total_size = 0

        for file in files:
            file_info = {
                "id": str(file.id),
                "filename": file.original_filename,
                "size": file.file_size,
                "mime_type": file.mime_type,
                "upload_date": file.upload_date.isoformat(),
                "tags": json.loads(file.tags) if file.tags else [],
                "selection_key": f"file:{file.id}",
                "storage_path": file.storage_path,
                "status": file.status,
            }

            file_list.append(file_info)
            total_size += file.file_size

        return {
            "datasource_id": str(datasource_id),
            "total_files": len(file_list),
            "total_size": total_size,
            "files": file_list,
            "selection_format": "file:file_id for individual files",
        }

    def search_files(
        self,
        session: Session,
        user: User,
        datasource_id: UUID,
        filename_pattern: str | None = None,
        tags: list[str] | None = None,
        mime_types: list[str] | None = None,
        status: FileStatus | None = None,
    ) -> list[UploadedFileResponse]:
        """Search uploaded files with filters. Ownership-checked."""
        datasource_repo = DataSourceRepository(session)
        file_repo = UploadedFileRepository(session)

        datasource = datasource_repo.get(datasource_id)
        if not datasource:
            raise HTTPException(status_code=404, detail="Datasource not found")

        if datasource.owner_id != user.id:
            raise HTTPException(
                status_code=403,
                detail="You don't have permission to access this datasource",
            )

        files = file_repo.search(
            datasource_id,
            filename_pattern=filename_pattern,
            tags=tags,
            mime_types=mime_types,
            status=status,
        )
        return [self._convert_to_response(file) for file in files]

    async def upload_text(
        self,
        session: Session,
        user: User,
        datasource_id: UUID,
        title: str,
        content: str,
    ) -> UploadedFileResponse:
        """Persist a free-text entry as a text/plain file.

        Reuses the same storage and DB shape as a normal upload so the
        indexing pipeline picks it up without special-casing.
        """
        datasource_repo = DataSourceRepository(session)
        file_repo = UploadedFileRepository(session)

        datasource = datasource_repo.get(datasource_id)
        if not datasource:
            raise HTTPException(status_code=404, detail="Datasource not found")
        if datasource.source_type != SourceType.FILE:
            raise HTTPException(status_code=400, detail="Invalid file datasource")
        if datasource.owner_id != user.id:
            raise HTTPException(
                status_code=403,
                detail="You don't have permission to upload to this datasource",
            )

        clean_title = (title or "").strip() or "Untitled"
        if not content or not content.strip():
            raise HTTPException(status_code=400, detail="Text content cannot be empty")

        # force .txt extension so downstream converters (and the browser
        # when re-downloading for edit) treat it as plain text even when
        # the user's title had no extension
        base_name = (
            clean_title
            if clean_title.lower().endswith(".txt")
            else f"{clean_title}.txt"
        )

        file_bytes = content.encode("utf-8")
        file_size = len(file_bytes)
        if file_size > LIBRARY_MAX_FILE_BYTES:
            raise HTTPException(status_code=400, detail="Text exceeds 100MB limit")

        file_hash = self.calculate_file_hash(file_bytes)
        mime_type = "text/plain"

        # the object is named by the row id, so generate it up front
        file_id = uuid.uuid4()
        stored_filename = f"{file_id}.txt"
        storage_path = get_library_file_path(
            user_id=user.id,
            file_id=file_id,
            extension=".txt",
        )

        # the row create below commits, which releases the pool lock
        self.check_storage_limit(session, datasource_id, file_size)

        uploaded_file = None
        try:
            uploaded_file = file_repo.create(
                {
                    "id": file_id,
                    "datasource_id": datasource_id,
                    "original_filename": base_name,
                    "stored_filename": stored_filename,
                    "file_size": file_size,
                    "mime_type": mime_type,
                    "file_hash": file_hash,
                    "storage_path": storage_path,
                    "tags": json.dumps(["free_text"]),
                    "is_free_text": True,
                    "status": FileStatus.UPLOADING,
                }
            )

            with tempfile.NamedTemporaryFile() as temp_file:
                temp_file.write(file_bytes)
                temp_file.flush()
                success = self.storage.upload_file(
                    local_path=temp_file.name,
                    storage_path=storage_path,
                    content_type=mime_type,
                )
                if not success:
                    raise Exception("Failed to upload text to storage")

            file_repo.update(uploaded_file, {"status": FileStatus.UPLOADED})
            logger.info(f"Successfully uploaded free-text entry: {base_name}")
            return self._convert_to_response(uploaded_file)

        except Exception as e:
            if uploaded_file:
                file_repo.update(
                    uploaded_file,
                    {"status": FileStatus.ERROR, "processing_error": str(e)},
                )
            logger.error(f"Error uploading free-text entry: {e}")
            raise HTTPException(status_code=500, detail="Text upload failed")

    def _convert_to_response(self, uploaded_file: UploadedFile) -> UploadedFileResponse:
        return UploadedFileResponse(
            id=uploaded_file.id,
            original_filename=uploaded_file.original_filename,
            file_size=uploaded_file.file_size,
            mime_type=uploaded_file.mime_type,
            tags=json.loads(uploaded_file.tags) if uploaded_file.tags else [],
            status=uploaded_file.status,
            upload_date=uploaded_file.upload_date,
            processed_date=uploaded_file.processed_date,
            extracted_text_length=uploaded_file.extracted_text_length,
            processing_error=uploaded_file.processing_error,
            selection_key=f"file:{uploaded_file.id}",
            storage_path=uploaded_file.storage_path or "",
            is_free_text=getattr(uploaded_file, "is_free_text", False),
        )


file_upload_manager = FileUploadManager()
