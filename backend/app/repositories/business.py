from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AIConversation, AIMessage, Favorite


class BusinessRepository:
    """Ownership-scoped reads; the caller owns the short transaction boundary.

    Phase 1.1 supplies no public authentication or mutation business APIs.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    async def conversation(self, user_id: int, conversation_id: int) -> AIConversation | None:
        result = await self.session.execute(
            select(AIConversation).where(
                AIConversation.id == conversation_id,
                AIConversation.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def message(self, user_id: int, message_id: int) -> AIMessage | None:
        result = await self.session.execute(
            select(AIMessage)
            .join(
                AIConversation,
                AIConversation.id == AIMessage.conversation_id,
            )
            .where(AIMessage.id == message_id, AIConversation.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def favorite(self, user_id: int, entity_id: str) -> Favorite | None:
        result = await self.session.execute(
            select(Favorite).where(
                Favorite.user_id == user_id,
                Favorite.entity_id == entity_id,
            )
        )
        return result.scalar_one_or_none()
