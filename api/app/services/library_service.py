"""User-library operations.

Every uploaded file and text entry lives in the user's single FILE
datasource (the "file pool"), and every web page in their single URL
datasource (the "URL pool"); Moodle connections are separate MOODLE
datasources owned by the user. Chatbots consume library content by
linking these datasources into their knowledge base with a per-link
selection, so the same item can serve many chatbots.
"""

import logging
from collections.abc import Callable
from uuid import UUID

from fastapi import HTTPException
from sqlmodel import Session, col, select

from app.models.enums import SourceType
from app.models.tables import (
    Chatbot,
    DataSource,
    KnowledgeBaseDatasourceLink,
    LibraryUrl,
    UploadedFile,
    User,
)
from app.services.selection_service import SelectionService

logger = logging.getLogger(__name__)

FILE_POOL_NAME = "Library files"
URL_POOL_NAME = "Library web pages"


class LibraryService:
    """Lookups and lifecycle for a user's library of datasources and files."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_file_pool(self, user: User) -> DataSource | None:
        """The user's FILE datasource, or None if they never uploaded anything."""
        return self.session.exec(
            select(DataSource)
            .where(DataSource.owner_id == user.id)
            .where(DataSource.source_type == SourceType.FILE)
            .order_by(col(DataSource.id))
        ).first()

    def get_or_create_file_pool(self, user: User) -> DataSource:
        """The user's FILE datasource, created on first use."""
        pool = self.get_file_pool(user)
        if pool is not None:
            return pool

        pool = DataSource(
            name=FILE_POOL_NAME,
            source_type=SourceType.FILE,
            owner_id=user.id,
        )
        self.session.add(pool)
        self.session.commit()
        self.session.refresh(pool)
        logger.info(
            "Created library file pool",
            extra={"user_id": str(user.id), "datasource_id": str(pool.id)},
        )
        return pool

    def get_url_pool(self, user: User) -> DataSource | None:
        """The user's URL datasource, or None if they never added a web page."""
        return self.session.exec(
            select(DataSource)
            .where(DataSource.owner_id == user.id)
            .where(DataSource.source_type == SourceType.URL)
            .order_by(col(DataSource.id))
        ).first()

    def get_or_create_url_pool(self, user: User) -> DataSource:
        """The user's URL datasource, created on first use."""
        pool = self.get_url_pool(user)
        if pool is not None:
            return pool

        pool = DataSource(
            name=URL_POOL_NAME,
            source_type=SourceType.URL,
            owner_id=user.id,
        )
        self.session.add(pool)
        self.session.commit()
        self.session.refresh(pool)
        logger.info(
            "Created library URL pool",
            extra={"user_id": str(user.id), "datasource_id": str(pool.id)},
        )
        return pool

    def get_owned_file(self, user: User, file_id: UUID) -> UploadedFile:
        """An uploaded file from the user's library. 404 when absent or not theirs."""
        uploaded_file = self.session.get(UploadedFile, file_id)
        if uploaded_file is None:
            raise HTTPException(status_code=404, detail="File not found")

        datasource = self.session.get(DataSource, uploaded_file.datasource_id)
        if datasource is None or datasource.owner_id != user.id:
            raise HTTPException(status_code=404, detail="File not found")

        return uploaded_file

    def get_owned_library_url(self, user: User, url_id: UUID) -> LibraryUrl:
        """A web page from the user's library. 404 when absent or not theirs."""
        library_url = self.session.get(LibraryUrl, url_id)
        if library_url is None:
            raise HTTPException(status_code=404, detail="URL not found")

        datasource = self.session.get(DataSource, library_url.datasource_id)
        if datasource is None or datasource.owner_id != user.id:
            raise HTTPException(status_code=404, detail="URL not found")

        return library_url

    def get_owned_datasource(
        self, user: User, datasource_id: UUID, source_type: SourceType
    ) -> DataSource:
        """A datasource of the given type from the user's library. 404 when absent or not theirs."""
        datasource = self.session.get(DataSource, datasource_id)
        if (
            datasource is None
            or datasource.owner_id != user.id
            or datasource.source_type != source_type
        ):
            raise HTTPException(status_code=404, detail="Datasource not found")
        return datasource

    def get_chatbots_linking_file(self, file_id: UUID) -> list[Chatbot]:
        """Chatbots whose knowledge base selects this file."""
        return self._chatbots_for_knowledge_bases(
            self._knowledge_bases_linking_selection(
                SelectionService.build_file_selection(file_id)
            )
        )

    def get_chatbots_linking_url(self, url_id: UUID) -> list[Chatbot]:
        """Chatbots whose knowledge base selects this web page."""
        return self._chatbots_for_knowledge_bases(
            self._knowledge_bases_linking_selection(
                SelectionService.build_url_selection(url_id)
            )
        )

    def get_chatbots_linking_datasource(self, datasource_id: UUID) -> list[Chatbot]:
        """Chatbots whose knowledge base links this datasource."""
        links = self.session.exec(
            select(KnowledgeBaseDatasourceLink).where(
                KnowledgeBaseDatasourceLink.datasource_id == datasource_id
            )
        ).all()
        kb_ids = {link.knowledge_base_id for link in links}
        return self._chatbots_for_knowledge_bases(kb_ids)

    def get_linked_chatbots_by_file(
        self, datasource_id: UUID
    ) -> dict[UUID, list[Chatbot]]:
        """Map of file id to the chatbots selecting it, across one datasource's links."""
        return self._linked_chatbots_by_item(
            datasource_id, SelectionService.extract_file_ids
        )

    def get_linked_chatbots_by_url(
        self, datasource_id: UUID
    ) -> dict[UUID, list[Chatbot]]:
        """Map of web page id to the chatbots selecting it, across one datasource's links."""
        return self._linked_chatbots_by_item(
            datasource_id, SelectionService.extract_url_ids
        )

    def get_knowledge_only_file_ids(self, knowledge_base_id: UUID) -> list[str]:
        """Ids of the knowledge-only files a knowledge base selects.

        Sent with every chat request so the RAG pipeline keeps these files
        out of citations.
        """
        links = self.session.exec(
            select(KnowledgeBaseDatasourceLink)
            .join(
                DataSource,
                col(DataSource.id) == col(KnowledgeBaseDatasourceLink.datasource_id),
            )
            .where(KnowledgeBaseDatasourceLink.knowledge_base_id == knowledge_base_id)
            .where(DataSource.source_type == SourceType.FILE)
        ).all()
        selected_ids = {
            file_id
            for link in links
            for file_id in SelectionService.extract_file_ids(
                SelectionService.parse_selections(link.selection)
            )
        }
        if not selected_ids:
            return []

        knowledge_only_ids = self.session.exec(
            select(UploadedFile.id)
            .where(col(UploadedFile.id).in_(selected_ids))
            .where(col(UploadedFile.knowledge_only).is_(True))
        ).all()
        return sorted(str(file_id) for file_id in knowledge_only_ids)

    def _knowledge_bases_linking_selection(self, selection_key: str) -> set[UUID]:
        """Knowledge base ids whose selection includes this selection key."""
        # LIKE prefilter on the JSON string; membership is confirmed by parsing
        candidate_links = self.session.exec(
            select(KnowledgeBaseDatasourceLink).where(
                col(KnowledgeBaseDatasourceLink.selection).contains(selection_key)
            )
        ).all()
        return {
            link.knowledge_base_id
            for link in candidate_links
            if selection_key in SelectionService.parse_selections(link.selection)
        }

    def _linked_chatbots_by_item(
        self,
        datasource_id: UUID,
        extract_ids: Callable[[list[str]], list[UUID]],
    ) -> dict[UUID, list[Chatbot]]:
        """Map of item id to the chatbots selecting it, across one datasource's links.

        ``extract_ids`` picks the ids of interest out of a parsed selection
        list, so the same walk serves files and web pages.
        """
        links = self.session.exec(
            select(KnowledgeBaseDatasourceLink).where(
                KnowledgeBaseDatasourceLink.datasource_id == datasource_id
            )
        ).all()

        kb_ids_by_item: dict[UUID, set[UUID]] = {}
        all_kb_ids: set[UUID] = set()
        for link in links:
            selections = SelectionService.parse_selections(link.selection)
            for item_id in extract_ids(selections):
                kb_ids_by_item.setdefault(item_id, set()).add(link.knowledge_base_id)
                all_kb_ids.add(link.knowledge_base_id)

        chatbots_by_kb: dict[UUID, list[Chatbot]] = {}
        for chatbot in self._chatbots_for_knowledge_bases(all_kb_ids):
            chatbots_by_kb.setdefault(chatbot.knowledge_base_id, []).append(chatbot)

        return {
            item_id: [
                chatbot
                for kb_id in sorted(kb_ids, key=str)
                for chatbot in chatbots_by_kb.get(kb_id, [])
            ]
            for item_id, kb_ids in kb_ids_by_item.items()
        }

    def _chatbots_for_knowledge_bases(self, kb_ids: set[UUID]) -> list[Chatbot]:
        if not kb_ids:
            return []
        return list(
            self.session.exec(
                select(Chatbot).where(col(Chatbot.knowledge_base_id).in_(kb_ids))
            ).all()
        )
