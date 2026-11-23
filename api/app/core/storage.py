import logging
import uuid
from datetime import timedelta

from minio import Minio
from minio.commonconfig import CopySource
from minio.error import S3Error

from app.core.config import settings

logger = logging.getLogger(__name__)

# S3 layout. Every prefix is a lifecycle unit and every object name is a
# DB id, so a GDPR erasure is one users/{user_id}/ prefix delete and
# reconciliation is exact key <-> row matching:
# - {namespace}/users/{user_id}/library/{file_id}{ext}: library files,
#   tracked per-object in UploadedFile.storage_path
# - {namespace}/users/{user_id}/connections/{datasource_id}/...: Moodle /
#   NextCloud sync caches, rebuilt by the worker on sync
# - {namespace}/users/{user_id}/connections/{datasource_id}/urls/{url_id}/...:
#   markdown of the fetched pages of one library web page (LibraryUrl id)
#   and their manifest, rewritten by the worker on every fetch
# - {namespace}/users/{user_id}/chatbots/{chatbot_id}/avatar/{asset}: and
#   .../header-logo/{asset}: chatbot assets, tracked in Chatbot columns
# - {namespace}/users/{user_id}/exports/{job_id}.zip: exported chatbot
#   archives, tracked by their export Job and deleted by the retention sweep


def get_user_base_path(user_id: uuid.UUID) -> str:
    return f"{settings.APP_S3_NAMESPACE}/users/{user_id}"


def get_library_file_path(
    user_id: uuid.UUID, file_id: uuid.UUID, extension: str
) -> str:
    return f"{get_user_base_path(user_id)}/library/{file_id}{extension}"


def get_connection_path(user_id: uuid.UUID, datasource_id: uuid.UUID) -> str:
    return f"{get_user_base_path(user_id)}/connections/{datasource_id}"


def get_library_url_path(
    user_id: uuid.UUID, datasource_id: uuid.UUID, url_id: uuid.UUID
) -> str:
    """Prefix holding the fetched pages of one library web page.

    Mirrored by get_library_url_path in sync/worker/src/core/storage_paths.py;
    the worker writes here and the API deletes from here.
    """
    return f"{get_connection_path(user_id, datasource_id)}/urls/{url_id}"


def get_chatbot_avatar_path(
    user_id: uuid.UUID, chatbot_id: uuid.UUID, stored_filename: str
) -> str:
    return (
        f"{get_user_base_path(user_id)}/chatbots/{chatbot_id}/avatar/{stored_filename}"
    )


def get_chatbot_header_logo_path(
    user_id: uuid.UUID, chatbot_id: uuid.UUID, stored_filename: str
) -> str:
    return (
        f"{get_user_base_path(user_id)}/chatbots/{chatbot_id}/header-logo/"
        f"{stored_filename}"
    )


def get_export_path(user_id: uuid.UUID, job_id: uuid.UUID) -> str:
    """Key of the archive an export job builds. The worker receives it in
    the export message and never builds it itself."""
    return f"{get_user_base_path(user_id)}/exports/{job_id}.zip"


def build_chatbot_avatar_url(
    chatbot_id: object, avatar_storage_path: str | None
) -> str | None:
    """Build the browser-facing URL for a chatbot avatar.

    Returns None when no custom avatar is set.
    Filename is appended as a cache-busting query param.
    """
    if not avatar_storage_path:
        return None
    cache_key = avatar_storage_path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return f"/api/v2/chatbots/{chatbot_id}/avatar?v={cache_key}"


def build_chatbot_header_logo_url(
    chatbot_id: object, header_logo_storage_path: str | None
) -> str | None:
    """Build the browser-facing URL for a chatbot's header logo.

    Returns None when no custom header logo is set.
    Filename is appended as a cache-busting query param.
    """
    if not header_logo_storage_path:
        return None
    cache_key = header_logo_storage_path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return f"/api/v2/chatbots/{chatbot_id}/header-logo?v={cache_key}"


class StorageManager:
    """S3/MinIO storage operations with user-based paths."""

    def __init__(self) -> None:
        self.client = Minio(
            endpoint=settings.MINIO_URL,
            access_key=settings.MINIO_ACCESS_KEY,
            secret_key=settings.MINIO_SECRET_KEY,
            region=settings.MINIO_REGION,
            secure=settings.MINIO_URL.startswith("https"),
        )
        self.bucket_name = settings.MINIO_BUCKET_NAME
        self._ensure_bucket_exists()

    def _ensure_bucket_exists(self) -> None:
        try:
            if not self.client.bucket_exists(bucket_name=self.bucket_name):
                self.client.make_bucket(bucket_name=self.bucket_name)
                logger.info(f"Created bucket: {self.bucket_name}")
        except S3Error as e:
            logger.error(f"Error checking/creating bucket: {e}")

    def check_connection(self) -> None:
        """Raises on failure."""
        self.client.bucket_exists(bucket_name=self.bucket_name)

    def upload_file(
        self,
        local_path: str,
        storage_path: str,
        content_type: str = "application/octet-stream",
    ) -> bool:
        try:
            self.client.fput_object(
                bucket_name=self.bucket_name,
                file_path=local_path,
                object_name=storage_path,
                content_type=content_type,
            )
            logger.info(f"Uploaded file to: {storage_path}")
            return True
        except S3Error as e:
            logger.error(f"Failed to upload file {storage_path}: {e}")
            return False

    def download_file(self, storage_path: str, local_path: str) -> bool:
        try:
            self.client.fget_object(
                bucket_name=self.bucket_name,
                file_path=local_path,
                object_name=storage_path,
            )
            logger.info(f"Downloaded file from: {storage_path}")
            return True
        except S3Error as e:
            logger.error(f"Failed to download file {storage_path}: {e}")
            return False

    def copy_file(self, source_path: str, dest_path: str) -> bool:
        """Server-side copy of an object within the bucket."""
        try:
            self.client.copy_object(
                bucket_name=self.bucket_name,
                object_name=dest_path,
                source=CopySource(self.bucket_name, source_path),
            )
            logger.info(f"Copied file: {source_path} -> {dest_path}")
            return True
        except S3Error as e:
            logger.error(f"Failed to copy file {source_path} to {dest_path}: {e}")
            return False

    def delete_file(self, storage_path: str) -> bool:
        try:
            self.client.remove_object(
                bucket_name=self.bucket_name, object_name=storage_path
            )
            logger.info(f"Deleted file: {storage_path}")
            return True
        except S3Error as e:
            logger.error(f"Failed to delete file {storage_path}: {e}")
            return False

    def delete_prefix(self, prefix: str) -> tuple[int, list[str]]:
        """Returns (files_deleted_count, errors_list)."""
        files_deleted = 0
        errors = []

        try:
            objects = self.client.list_objects(
                bucket_name=self.bucket_name, prefix=prefix, recursive=True
            )

            for obj in objects:
                try:
                    self.client.remove_object(
                        bucket_name=self.bucket_name, object_name=obj.object_name
                    )
                    files_deleted += 1
                    logger.debug(f"Deleted: {obj.object_name}")
                except S3Error as e:
                    error_msg = f"Failed to delete {obj.object_name}: {str(e)}"
                    errors.append(error_msg)
                    logger.error(error_msg)

        except S3Error as e:
            error_msg = f"Failed to list objects under {prefix}: {str(e)}"
            errors.append(error_msg)
            logger.error(error_msg)

        if files_deleted > 0:
            logger.info(f"Deleted {files_deleted} files under prefix: {prefix}")

        return files_deleted, errors

    def delete_connection_files(
        self, user_id: uuid.UUID, datasource_id: uuid.UUID
    ) -> tuple[int, list[str]]:
        prefix = f"{get_connection_path(user_id, datasource_id)}/"
        return self.delete_prefix(prefix)

    def delete_user_files(self, user_id: uuid.UUID) -> tuple[int, list[str]]:
        """Delete ALL files for a user (use with caution!)."""
        prefix = f"{get_user_base_path(user_id)}/"
        return self.delete_prefix(prefix)

    def list_files(self, prefix: str, recursive: bool = True) -> list[str]:
        try:
            objects = self.client.list_objects(
                bucket_name=self.bucket_name, prefix=prefix, recursive=recursive
            )
            return [obj.object_name for obj in objects]
        except S3Error as e:
            logger.error(f"Failed to list objects under {prefix}: {e}")
            return []

    def file_exists(self, storage_path: str) -> bool:
        try:
            self.client.stat_object(
                bucket_name=self.bucket_name, object_name=storage_path
            )
            return True
        except S3Error:
            return False

    def get_file_url(self, storage_path: str, expires_hours: int = 1) -> str | None:
        """Returns presigned URL or None on error."""
        try:
            url = self.client.presigned_get_object(
                bucket_name=self.bucket_name,
                object_name=storage_path,
                expires=timedelta(hours=expires_hours),
            )
            return url
        except S3Error as e:
            logger.error(f"Failed to generate presigned URL for {storage_path}: {e}")
            return None
