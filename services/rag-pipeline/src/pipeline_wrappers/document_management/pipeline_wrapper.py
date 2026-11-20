from typing import Any

from config import (
    EMBEDDING_DIM,
    QDRANT_HNSW_CONFIG,
    QDRANT_INDEX,
    QDRANT_TIMEOUT,
    QDRANT_URL,
)
from hayhooks import BasePipelineWrapper
from haystack_integrations.document_stores.qdrant import QdrantDocumentStore
from index_config import layout_for_management
from loguru import logger

from .operations import (
    delete_documents,
    delete_index,
    get_file_content,
    get_index_inventory,
    get_stats,
    list_files,
    rename_file,
)


class DocumentManagementPipelineWrapper(BasePipelineWrapper):
    """Document management operations (list, delete, stats, rename)."""

    def setup(self) -> None:
        self._document_stores: dict[str, QdrantDocumentStore] = {}
        self._default_index = QDRANT_INDEX

        self.document_store = self._get_document_store()
        logger.info(
            f"Connected to default document store with sparse embeddings: {self.document_store.use_sparse_embeddings}"
        )

    def _get_document_store(self, index_name: str | None = None) -> QdrantDocumentStore:
        if index_name is None:
            index_name = self._default_index

        if index_name not in self._document_stores:
            # match the existing collection so list/stats/delete never mismatch
            # and raise on a sparse collection.
            layout = layout_for_management(index_name)
            logger.info(
                f"Creating document store for index: {index_name} with sparse embeddings: {layout.has_sparse}"
            )
            self._document_stores[index_name] = QdrantDocumentStore(
                url=QDRANT_URL,
                index=index_name,
                embedding_dim=EMBEDDING_DIM,
                recreate_index=False,
                use_sparse_embeddings=layout.has_sparse,
                sparse_idf=layout.sparse_idf,
                hnsw_config=QDRANT_HNSW_CONFIG,
                timeout=QDRANT_TIMEOUT,
            )

        return self._document_stores[index_name]

    def run_api(
        self,
        action: str,
        file_paths: list[str] | None = None,
        file_names: list[str] | None = None,
        index_name: str | None = None,
        confirm_index_deletion: bool = False,
        file_name: str | None = None,
        file_id: str | None = None,
        file_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Document management API.

        :param action: 'list', 'delete', 'stats', 'inventory',
            'get_file_content', or 'rename'.
        :param file_id: file UUID, preferred over file_name for
            get_file_content; the file to rename for rename.
        :param file_name: the new display name for rename.
        :param file_ids: stable meta.file_id values for rename-proof delete.
        """
        try:
            # inventory uses a raw client and must not build a document store:
            # store init creates a missing collection as a side effect, while a
            # missing collection is a valid empty inventory.
            if action == "inventory":
                return get_index_inventory(index_name or self._default_index)
            # rename also uses a raw client, for the same reason
            if action == "rename":
                if not index_name or not file_id or not file_name:
                    return {
                        "success": False,
                        "action": "rename",
                        "error": "rename requires index_name, file_id and file_name",
                        "index_name": index_name,
                        "documents_renamed": 0,
                    }
                return rename_file(index_name, file_id, file_name)

            # delete with index_name but no file selectors targets the whole index
            if (
                action == "delete"
                and index_name is not None
                and not file_paths
                and not file_names
                and not file_ids
            ):
                return delete_index(
                    self._get_document_store,
                    lambda ds, idx: get_stats(ds, idx, self._default_index),
                    self._document_stores,
                    index_name,
                    confirm_index_deletion,
                    self._default_index,
                )

            document_store = self._get_document_store(index_name)

            if action == "list":
                return list_files(document_store, index_name, self._default_index)
            elif action == "delete":
                return delete_documents(
                    document_store,
                    file_paths,
                    file_names,
                    index_name,
                    self._default_index,
                    file_ids=file_ids,
                )
            elif action == "stats":
                return get_stats(document_store, index_name, self._default_index)
            elif action == "get_file_content":
                return get_file_content(
                    document_store, file_name, index_name, self._default_index, file_id
                )
            else:
                return {
                    "success": False,
                    "error": f"Unknown action: {action}. Valid actions: list, delete, stats, inventory, get_file_content, rename",
                    "index_name": index_name or self._default_index,
                }
        except Exception as e:
            logger.error(f"Error in document management action '{action}': {e}")
            return {
                "success": False,
                "error": str(e),
                "index_name": index_name or self._default_index,
            }

    async def run_api_async(
        self,
        action: str,
        file_paths: list[str] | None = None,
        file_names: list[str] | None = None,
        index_name: str | None = None,
        confirm_index_deletion: bool = False,
        file_name: str | None = None,
        file_id: str | None = None,
        file_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        return self.run_api(
            action,
            file_paths,
            file_names,
            index_name,
            confirm_index_deletion,
            file_name,
            file_id,
            file_ids,
        )


PipelineWrapper = DocumentManagementPipelineWrapper
