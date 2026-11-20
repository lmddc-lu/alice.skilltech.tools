from datetime import datetime

from sqlalchemy import delete
from sqlmodel import Session, col, select

from app.models.tables import ChatCompletionError
from app.repositories.base import BaseRepository


class ChatCompletionErrorRepository(BaseRepository[ChatCompletionError]):
    def __init__(self, session: Session):
        super().__init__(session, ChatCompletionError)

    def add(self, error: ChatCompletionError) -> None:
        self.session.add(error)
        self.session.commit()

    def list_since(self, since: datetime, limit: int) -> list[ChatCompletionError]:
        """Errors recorded at or after ``since``, newest first."""
        statement = (
            select(ChatCompletionError)
            .where(col(ChatCompletionError.created_at) >= since)
            .order_by(col(ChatCompletionError.created_at).desc())
            .limit(limit)
        )
        return list(self.session.exec(statement))

    def delete_older_than(self, cutoff: datetime) -> int:
        """Delete errors recorded before ``cutoff``; returns how many."""
        result = self.session.exec(
            delete(ChatCompletionError).where(
                col(ChatCompletionError.created_at) < cutoff
            )
        )
        self.session.commit()
        return result.rowcount
