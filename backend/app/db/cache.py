import json
import re
from dataclasses import dataclass
from typing import Any, Protocol

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.errors import DependencyUnavailable


class JsonStore(Protocol):
    async def get_json(self, scope: str, key: str) -> "CacheRead": ...
    async def set_json(self, scope: str, key: str, value: Any, ttl: int | None = None) -> None: ...
    async def delete(self, scope: str, key: str) -> None: ...


@dataclass(frozen=True)
class CacheRead:
    hit: bool
    value: Any = None


class RedisJsonStore:
    """JSON 存储基础层：保留 hit 与 value 的区别，因此 JSON null 也是有效缓存命中。

    业务 Cache Aside、并发闸门、TTL 抖动由 Service 层组合，基础层不吞掉连接异常。
    """

    def __init__(self, redis: Redis, namespace: str, data_version: str, default_ttl: int):
        if default_ttl < 1:
            raise ValueError("TTL must be positive")
        self.redis, self.namespace, self.data_version, self.default_ttl = (
            redis,
            namespace,
            data_version,
            default_ttl,
        )

    def key(self, scope: str, key: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", scope) or not re.fullmatch(
            r"[A-Za-z0-9:_.-]{1,160}", key
        ):
            raise ValueError("Invalid cache key component")
        return f"{self.namespace}:{self.data_version}:{scope}:{key}"

    async def get_json(self, scope: str, key: str) -> CacheRead:
        try:
            raw = await self.redis.get(self.key(scope, key))
        except RedisError as exc:
            raise DependencyUnavailable("redis") from exc
        return CacheRead(False) if raw is None else CacheRead(True, json.loads(raw))

    async def set_json(self, scope: str, key: str, value: Any, ttl: int | None = None) -> None:
        ttl = self.default_ttl if ttl is None else ttl
        if not isinstance(ttl, int) or ttl < 1:
            raise ValueError("TTL must be a positive integer")
        payload = json.dumps(value, ensure_ascii=False, allow_nan=False)
        try:
            await self.redis.set(self.key(scope, key), payload, ex=ttl)
        except RedisError as exc:
            raise DependencyUnavailable("redis") from exc

    async def delete(self, scope: str, key: str) -> None:
        try:
            await self.redis.delete(self.key(scope, key))
        except RedisError as exc:
            raise DependencyUnavailable("redis") from exc
