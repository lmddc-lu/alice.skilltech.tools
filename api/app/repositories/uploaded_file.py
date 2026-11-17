from uuid import UUID

from sqlmodel import Session, col, func, select

from app.models.enums import FileStatus
from app.models.tables import UploadedFile
from app.repositories.base import BaseRepository


class UploadedFileRepository(BaseRepository[UploadedFile]):
    def __init__(self, session: Session):
        super().__init__(session, UploadedFile)

    def get_by_datasource(
        self,
        datasource_id: UUID,
        *,
        skip: int = 0,
        limit: int = 100,
        status: FileStatus | None = None,
    ) -> list[UploadedFile]:
        statement = select(UploadedFile).where(
            UploadedFile.datasource_id == datasource_id
        )

        if status:
            statement = statement.where(UploadedFile.status == status)

        statement = (
            statement.order_by(col(UploadedFile.upload_date).desc())
            .offset(skip)
            .limit(limit)
        )
        return list(self.session.exec(statement))

    def total_size(self, datasource_id: UUID) -> int:
        """Sum of file_size over every file of the datasource, whatever its status."""
        statement = select(func.coalesce(func.sum(UploadedFile.file_size), 0)).where(
            UploadedFile.datasource_id == datasource_id
        )
        return int(self.session.exec(statement).one())

    def get_uploaded_and_processed(self, datasource_id: UUID) -> list[UploadedFile]:
        statement = (
            select(UploadedFile)
            .where(
                UploadedFile.datasource_id == datasource_id,
                col(UploadedFile.status).in_(
                    [FileStatus.UPLOADED, FileStatus.PROCESSED]
                ),
            )
            .order_by(UploadedFile.original_filename)
        )

        return list(self.session.exec(statement))

    def find_reusable(
        self, datasource_id: UUID, file_hash: str, is_free_text: bool
    ) -> UploadedFile | None:
        """Oldest uploaded file of the datasource with this content and kind,
        so an import can reuse it instead of storing a copy."""
        statement = (
            select(UploadedFile)
            .where(
                UploadedFile.datasource_id == datasource_id,
                UploadedFile.file_hash == file_hash,
                UploadedFile.is_free_text == is_free_text,
                UploadedFile.status == FileStatus.UPLOADED,
            )
            .order_by(col(UploadedFile.upload_date), col(UploadedFile.id))
            .limit(1)
        )
        return self.session.exec(statement).first()

    def search(
        self,
        datasource_id: UUID,
        *,
        filename_pattern: str | None = None,
        tags: list[str] | None = None,
        mime_types: list[str] | None = None,
        status: FileStatus | None = None,
    ) -> list[UploadedFile]:
        statement = select(UploadedFile).where(
            UploadedFile.datasource_id == datasource_id
        )

        if filename_pattern:
            statement = statement.where(
                col(UploadedFile.original_filename).ilike(f"%{filename_pattern}%")
            )

        if tags:
            # match any of the tags
            for tag in tags:
                statement = statement.where(col(UploadedFile.tags).ilike(f'%"{tag}"%'))

        if mime_types:
            statement = statement.where(col(UploadedFile.mime_type).in_(mime_types))

        if status:
            statement = statement.where(UploadedFile.status == status)

        statement = statement.order_by(col(UploadedFile.upload_date).desc())
        return list(self.session.exec(statement))
