"""Short-term conversation focus scoped to the authenticated user and conversation."""

import json
from uuid import UUID

from pydantic import BaseModel, Field
from redis.exceptions import RedisError

from app.core.errors import DependencyUnavailable
from app.db.cache import RedisJsonStore
from app.rag.rewrite import EntityRef

_REMEMBER = """
if redis.call('GET', KEYS[1]) == 'null' then return 0 end
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
return 1
"""


class ConversationFocus(BaseModel):
    data_version: str
    entities: list[EntityRef] = Field(max_length=6)


class ConversationMemory:
    def __init__(self, redis, namespace: str, ttl: int):
        self.store = RedisJsonStore(redis, namespace, "v1", ttl)

    @staticmethod
    def identifier(user_id, conversation_id: UUID) -> str:
        return f"{user_id}:{conversation_id.hex}"

    async def load(self, user_id, conversation_id: UUID, version: str) -> list[EntityRef]:
        result = await self.store.get_json("focus", self.identifier(user_id, conversation_id))
        if result.value is None:
            return []
        focus = ConversationFocus.model_validate(result.value)
        return focus.entities if focus.data_version == version else []

    async def save(self, user_id, conversation_id: UUID, version: str, entities: list[dict]) -> bool:
        payload = ConversationFocus(data_version=version, entities=entities[:6]).model_dump(mode="json")
        key = self.store.key("focus", self.identifier(user_id, conversation_id))
        try:
            return bool(await self.store.redis.eval(
                _REMEMBER, 1, key, json.dumps(payload, ensure_ascii=False), self.store.default_ttl
            ))
        except RedisError as exc:
            raise DependencyUnavailable("redis") from exc

    async def clear(self, user_id, conversation_id: UUID) -> None:
        # A tombstone prevents an in-flight request from repopulating the cleared conversation.
        await self.store.set_json("focus", self.identifier(user_id, conversation_id), None)
