import json
import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlmodel import Session, select

from app.core.config import settings
from app.models.enums import KnowledgeBaseStatus, SourceType, SyncErrorCode
from app.models.tables import (
    Chatbot,
    DataSource,
    KnowledgeBaseDatasourceLink,
    LibraryUrl,
    UploadedFile,
    User,
)
from app.repositories.knowledge_base import KnowledgeBaseRepository
from app.services.index_manifest import (
    desired_manifest,
    wire_config_for_manifest,
    wire_embedding_config,
)
from app.services.rag_service import delete_knowledge_by_local_id
from app.services.selection_service import SelectionService

logger = logging.getLogger(__name__)


class KnowledgebaseService:
    """Knowledge base lifecycle, sync preparation, and sync-result handlers."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.kb_repo = KnowledgeBaseRepository(session)

    def delete_knowledgebase_with_validation(
        self, kb_id: str, user: User
    ) -> dict[str, Any]:
        """Delete a KB, its datasource links, and its vector index.

        Datasources and uploaded files are library items owned by the
        user and survive the KB: only the links to them are removed.
        """
        try:
            kb_uuid = UUID(kb_id)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Invalid knowledge base ID format"
            )

        knowledge_base = self.kb_repo.get(kb_uuid)
        if not knowledge_base:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        if knowledge_base.user_id != user.id:
            raise HTTPException(
                status_code=403,
                detail="You don't have permission to delete this knowledge base",
            )

        linked_chatbots = self.session.exec(
            select(Chatbot).where(Chatbot.knowledge_base_id == kb_uuid)
        ).all()

        if linked_chatbots:
            chatbot_names = [chatbot.name for chatbot in linked_chatbots]
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Cannot delete knowledge base. It is being used by chatbots.",
                    "linked_chatbots": chatbot_names,
                    "chatbot_count": len(linked_chatbots),
                    "suggestion": "Please delete or reassign the linked chatbots first.",
                },
            )

        # link rows are removed by the ORM with the KB (many-to-many
        # secondary table); counted here for the response only
        kb_links = self.session.exec(
            select(KnowledgeBaseDatasourceLink).where(
                KnowledgeBaseDatasourceLink.knowledge_base_id == kb_uuid
            )
        ).all()

        deleted_index = False
        vector_index_error: str | None = None
        try:
            deleted_index = delete_knowledge_by_local_id(str(kb_uuid))
            if deleted_index:
                logger.info(f"Successfully deleted the vector index {kb_id}")
            else:
                vector_index_error = (
                    f"Vector index {kb_id} delete returned no confirmation "
                    "(may already be absent or Hayhooks unreachable)"
                )
                logger.warning(vector_index_error)
        except Exception as e:
            vector_index_error = f"Failed to delete vector index {kb_id}: {e}"
            logger.error(vector_index_error)

        deleted_kb = self.kb_repo.delete(kb_uuid)
        if not deleted_kb:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        self.session.commit()

        return {
            "message": "Knowledge base deleted successfully",
            "knowledge_base_id": kb_id,
            "deleted_index": deleted_index,
            "vector_index_error": vector_index_error,
            "links_deleted": len(kb_links),
        }

    def knowledge_base_has_content(self, kb_id: UUID) -> bool:
        """True when any datasource link carries a non-empty selection."""
        links = self.session.exec(
            select(KnowledgeBaseDatasourceLink).where(
                KnowledgeBaseDatasourceLink.knowledge_base_id == kb_id
            )
        ).all()
        return any(SelectionService.parse_selections(link.selection) for link in links)

    def clear_knowledgebase_index(self, kb_id: UUID) -> bool:
        """Drop a KB's vector index after its last selection was removed.

        Resets the manifest so the next build stamps fresh, and returns
        whether the index deletion was confirmed. State is reset even when
        the index delete fails: with no selections left, chat is blocked
        by the no-content guard, so stale chunks can never surface.
        """
        knowledge_base = self.kb_repo.get(kb_id)
        if not knowledge_base:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        deleted_index = False
        try:
            deleted_index = delete_knowledge_by_local_id(str(kb_id))
        except Exception as e:
            logger.error(f"Failed to delete vector index {kb_id}: {e}")

        knowledge_base.index_manifest = None
        knowledge_base.status = KnowledgeBaseStatus.READY
        knowledge_base.last_sync_error = None
        self.session.commit()
        return deleted_index

    def prepare_haystack_sync(
        self,
        kb_id: str,
        user: User,
        force: bool = False,
        force_ocr: bool = False,
    ) -> dict[str, Any]:
        """Build the Haystack sync payload for a KB. User email is included for storage path resolution."""
        try:
            kb_uuid = UUID(kb_id)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Invalid knowledge base ID format"
            )

        knowledge_base = self.kb_repo.get(kb_uuid)
        if not knowledge_base:
            raise HTTPException(status_code=404, detail="Knowledge base not found")

        if knowledge_base.user_id != user.id:
            raise HTTPException(
                status_code=403,
                detail="You don't have permission to sync this knowledge base",
            )

        if knowledge_base.status == KnowledgeBaseStatus.PROCESSING:
            raise HTTPException(
                status_code=409,
                detail="Knowledge base is already being synchronized",
            )

        datasources_data: list[dict[str, Any]] = []
        datasources_links = self.session.exec(
            select(KnowledgeBaseDatasourceLink).where(
                KnowledgeBaseDatasourceLink.knowledge_base_id == kb_uuid
            )
        ).all()

        if not datasources_links:
            raise HTTPException(
                status_code=400,
                detail="No data sources configured for this knowledge base",
            )

        for datasource_link in datasources_links:
            datasource = self.session.get(DataSource, datasource_link.datasource_id)
            if not datasource:
                logger.error(f"Datasource {datasource_link.datasource_id} not found")
                continue

            try:
                selected_files = (
                    json.loads(datasource_link.selection)
                    if datasource_link.selection
                    else []
                )
            except json.JSONDecodeError:
                logger.warning(f"Invalid selection data for datasource {datasource.id}")
                selected_files = []

            if not selected_files:
                logger.info(
                    f"No files selected for datasource {datasource.id}, skipping"
                )
                continue

            datasource_owner_email = (
                datasource.owner.email if datasource.owner else user.email
            )
            datasource_owner_role = (
                datasource.owner.role if datasource.owner else user.role
            )

            datasource_info = {
                "datasource_id": str(datasource.id),
                "source_type": datasource.source_type,
                "owner_id": str(datasource.owner_id),
                "owner_email": datasource_owner_email,
                "owner_role": datasource_owner_role,
                "selected_files": selected_files,
            }

            if datasource.source_type == SourceType.FILE:
                resolved_files = []
                for selection in selected_files:
                    if selection.startswith("file:"):
                        file_id = selection.split(":", 1)[1]
                        try:
                            uploaded_file = self.session.get(
                                UploadedFile, UUID(file_id)
                            )
                            if (
                                uploaded_file
                                and uploaded_file.datasource_id == datasource.id
                            ):
                                if not uploaded_file.storage_path:
                                    raise ValueError(
                                        f"UploadedFile {uploaded_file.id} has no "
                                        "storage_path recorded"
                                    )
                                storage_path = uploaded_file.storage_path
                                resolved_files.append(
                                    {
                                        "path": storage_path,
                                        "file_id": file_id,
                                        "filename": uploaded_file.original_filename,
                                        "mime_type": uploaded_file.mime_type,
                                    }
                                )
                                logger.info(f"Resolved {selection} to {storage_path}")
                            else:
                                logger.warning(
                                    f"File not found for selection: {selection}"
                                )
                        except Exception as e:
                            logger.error(f"Error resolving file {selection}: {e}")

                datasource_info["selected_files"] = resolved_files
                logger.info(
                    f"Resolved {len(resolved_files)} files for FILE datasource {datasource.id}"
                )

            elif datasource.source_type == SourceType.URL:
                resolved_urls = []
                for url_id in SelectionService.extract_url_ids(selected_files):
                    library_url = self.session.get(LibraryUrl, url_id)
                    if library_url is None:
                        logger.warning(f"Library URL {url_id} not found, skipping")
                        continue
                    if library_url.datasource_id != datasource.id:
                        logger.warning(
                            f"Library URL {url_id} does not belong to datasource "
                            f"{datasource.id}, skipping"
                        )
                        continue
                    # the worker reads the entry's stored pages by its id
                    resolved_urls.append(
                        {"url_id": str(library_url.id), "url": library_url.url}
                    )

                datasource_info["selected_files"] = resolved_urls
                logger.info(
                    f"Resolved {len(resolved_urls)} web pages for URL "
                    f"datasource {datasource.id}"
                )

            elif (
                datasource.source_type == SourceType.MOODLE and datasource.moodle_config
            ):
                datasource_info.update(
                    {
                        "moodle_domain": datasource.moodle_config.domain,
                        "moodle_token": datasource.moodle_config.token,
                    }
                )
            elif (
                datasource.source_type == SourceType.NEXTCLOUD
                and datasource.nextcloud_config
            ):
                datasource_info.update(
                    {
                        "nextcloud_url": datasource.nextcloud_config.url,
                        "nextcloud_username": datasource.nextcloud_config.username,
                        "nextcloud_password": datasource.nextcloud_config.password,
                    }
                )

            datasources_data.append(datasource_info)

        if not datasources_data:
            raise HTTPException(
                status_code=400,
                detail="No valid data sources with selected files found",
            )

        self.kb_repo.update_knowledge_base(
            knowledge_base_id=kb_uuid,
            status="processing",
            last_sync_error=None,
        )

        sync_job = {
            "knowledge_base_id": str(knowledge_base.id),
            "knowledge_base_name": knowledge_base.name,
            "knowledge_base_description": knowledge_base.description or "",
            "owner_id": str(user.id),
            "owner_email": user.email,
            "haystack_url": settings.HAYSTACK_INGESTION_URL,
            "datasources": datasources_data,
            "force": force,
            "force_ocr": force_ocr,
            # A forced sync recreates the collection, so build it with the
            # desired config (the manifest is restamped to match on completion).
            # An incremental add must reuse the model the collection was built
            # with (its stored manifest) so new chunks match the existing
            # vectors; otherwise a pending model swap corrupts the collection.
            "embedding_config": (
                wire_embedding_config()
                if force
                else wire_config_for_manifest(knowledge_base.index_manifest)
            ),
        }

        logger.info(f"Started knowledge base sync for {kb_id}")

        total_selections = sum(len(ds["selected_files"]) for ds in datasources_data)

        return {
            "message": "Knowledge base synchronization started",
            "knowledge_base_id": kb_id,
            "datasources_count": len(datasources_data),
            "total_selections": total_selections,
            "auto_download": True,
            "force": force,
            "sync_job": sync_job,
        }

    def handle_knowledgebase_sync_completion(self, message: dict[str, Any]) -> None:
        """Handle completed KB sync jobs.

        "Completed" covers full and partial success (at least one file
        indexed). If every file failed, the worker raises upstream and
        handle_knowledgebase_sync_failure runs instead.
        """
        kb_id = message.get("knowledge_base_id")
        files_processed = message.get("files_processed", 0)
        files_succeeded = message.get("files_succeeded", files_processed)
        files_failed = message.get("files_failed", 0)
        files_downloaded = message.get("files_downloaded", 0)
        force = bool(message.get("force", False))

        if not kb_id:
            logger.error("Missing knowledge_base_id in KB sync completion message")
            return

        knowledge_base = self.kb_repo.get(UUID(kb_id))
        if knowledge_base is None:
            logger.warning(f"Knowledge base {kb_id} not found")
            return

        # surface partial failures on the KB so the user notices without
        # drilling into job detail. empty on full success, a code on partial;
        # the failed-file count is recomputed client-side from the file states
        last_sync_error = SyncErrorCode.PARTIAL_FAILURE if files_failed else None

        # Stamp the index manifest only when the collection was (re)built under
        # the current config: a forced sync recreates it, and a brand-new KB
        # (no manifest yet) builds it fresh. An incremental add to an
        # already-stamped collection leaves the manifest untouched, so a drifted
        # collection is never silently marked as fresh. See index_manifest.
        new_manifest = None
        if force or knowledge_base.index_manifest is None:
            new_manifest = desired_manifest().to_json()

        self.kb_repo.update_knowledge_base(
            knowledge_base_id=UUID(kb_id),
            status="ready",
            last_sync=datetime.now(UTC),
            last_sync_error=last_sync_error,
            index_manifest=new_manifest,
        )

        logger.info(
            f"Updated knowledge base {kb_id} status: ready. "
            f"Downloaded {files_downloaded} files, "
            f"{files_succeeded} succeeded, {files_failed} failed."
        )

    def handle_knowledgebase_sync_failure(self, message: dict[str, Any]) -> None:
        kb_id = message.get("knowledge_base_id")
        error_message = message.get("error", "Unknown error")
        files_downloaded = message.get("files_downloaded", 0)

        if not kb_id:
            logger.error("Missing knowledge_base_id in KB sync failure message")
            return

        knowledge_base = self.kb_repo.get(UUID(kb_id))
        if knowledge_base is None:
            logger.warning(f"Knowledge base {kb_id} not found")
            return

        # the worker names the reason when the owner can act on it; an unknown
        # code is a worker/API contract mismatch and raises
        sync_error_code = message.get("sync_error_code")
        last_sync_error = (
            SyncErrorCode(sync_error_code) if sync_error_code else SyncErrorCode.FAILED
        )

        self.kb_repo.update_knowledge_base(
            knowledge_base_id=UUID(kb_id),
            status="error",
            last_sync_error=last_sync_error,
        )

        logger.warning(
            f"Updated knowledge base {kb_id} status: error - {error_message}. "
            f"Downloaded {files_downloaded} files before failure."
        )
