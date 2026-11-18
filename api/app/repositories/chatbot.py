import uuid
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, func, update
from sqlmodel import Session, col, select

from app.models.tables import Chatbot, ChatbotBase, ChatMessage, ChatSession
from app.repositories.base import BaseRepository


class ChatbotRepository(BaseRepository[Chatbot]):
    def __init__(self, session: Session):
        super().__init__(session, Chatbot)

    def get_by_owner(
        self, owner_id: UUID, *, skip: int = 0, limit: int = 100
    ) -> list[Chatbot]:
        statement = (
            select(Chatbot)
            .where(col(Chatbot.owner_id) == owner_id)
            .order_by(col(Chatbot.position), col(Chatbot.created_at).desc())
            .offset(skip)
            .limit(limit)
        )
        return list(self.session.exec(statement))

    def get_ids_by_owner(self, owner_id: UUID) -> set[UUID]:
        statement = select(Chatbot.id).where(col(Chatbot.owner_id) == owner_id)
        return set(self.session.exec(statement))

    def set_order(self, owner_id: UUID, chatbot_ids: list[UUID]) -> None:
        """Give each of the owner's chatbots its index in ``chatbot_ids`` as
        position. ``updated_at`` is left alone: moving a chatbot on the
        dashboard does not edit it."""
        for position, chatbot_id in enumerate(chatbot_ids):
            self.session.exec(
                update(Chatbot)
                .where(
                    col(Chatbot.id) == chatbot_id,
                    col(Chatbot.owner_id) == owner_id,
                )
                .values(position=position)
            )
        self.session.commit()

    def get_many(self, ids: set[UUID]) -> dict[UUID, Chatbot]:
        """Chatbots by id; ids of deleted chatbots are simply missing."""
        if not ids:
            return {}
        statement = select(Chatbot).where(col(Chatbot.id).in_(ids))
        return {chatbot.id: chatbot for chatbot in self.session.exec(statement)}

    def create_chatbot(self, chatbot: ChatbotBase, owner_id: uuid.UUID) -> Chatbot:
        """Create the chatbot first on the owner's dashboard."""
        top_position = self.session.exec(
            select(func.min(Chatbot.position)).where(col(Chatbot.owner_id) == owner_id)
        ).one()
        position = 0 if top_position is None else top_position - 1
        db_chatbot = Chatbot(
            **chatbot.model_dump(), owner_id=owner_id, position=position
        )
        self.session.add(db_chatbot)
        self.session.commit()
        self.session.refresh(db_chatbot)
        return db_chatbot

    def update_chatbot(
        self, chatbot_id: uuid.UUID, chatbot_in: ChatbotBase | dict[str, Any]
    ) -> Chatbot:
        db_chatbot = self.session.exec(
            select(Chatbot).where(col(Chatbot.id) == chatbot_id)
        ).first()
        if not db_chatbot:
            raise HTTPException(status_code=404, detail="Chatbot not found")

        if isinstance(chatbot_in, dict):
            update_data = chatbot_in
        else:
            update_data = chatbot_in.model_dump(exclude_unset=True)

        for key, value in update_data.items():
            setattr(db_chatbot, key, value)

        db_chatbot.updated_at = datetime.now(UTC)
        self.session.commit()
        self.session.refresh(db_chatbot)
        return db_chatbot

    def delete_with_sessions(self, chatbot_id: uuid.UUID) -> Chatbot:
        db_chatbot = self.session.exec(
            select(Chatbot).where(col(Chatbot.id) == chatbot_id)
        ).first()
        if not db_chatbot:
            raise HTTPException(status_code=404, detail="Chatbot not found")

        chatsessions = self.session.exec(
            select(ChatSession).where(col(ChatSession.chatbot_id) == chatbot_id)
        ).all()

        for chatsession in chatsessions:
            self.session.exec(
                delete(ChatMessage).where(
                    col(ChatMessage.chat_session_id) == chatsession.id
                )
            )
            self.session.exec(
                delete(ChatSession).where(col(ChatSession.id) == chatsession.id)
            )

        self.session.delete(db_chatbot)
        self.session.commit()
        return db_chatbot

    def increment_chat_request_count(self, chatbot_id: uuid.UUID) -> None:
        self.session.exec(
            update(Chatbot)
            .where(col(Chatbot.id) == chatbot_id)
            .values(
                chat_request_count=Chatbot.chat_request_count + 1,
                last_chat_request_at=datetime.now(UTC),
            )
        )
        self.session.commit()
