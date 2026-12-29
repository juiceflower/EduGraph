"""公共只读数据的 Cache Aside：空值、TTL 抖动、有界重建、故障限量回源。

锁只用于减少重复查询。它不替代业务事务，也不保证 Redis 集群故障下的强一致性。
"""

import asyncio
import hashlib
import json
import logging
import random
import secrets
import time
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import HTTPException
from redis.exceptions import RedisError

from app.core.errors import DependencyUnavailable
from app.core.metrics import cache_outcomes, request_id_context
from app.db.cache import RedisJsonStore

logger = logging.getLogger("edugraph")

# 释放与回填都验证持有者。尤其不能先 GET 再 SET/DEL：两步之间锁可能已经过期。
RELEASE_LOCK = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""
FILL_IF_OWNER = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[3])
    return 1
end
return 0
"""


def query_hash(parameters: dict) -> str:
    """只排序字典键，不擅自删空格/改大小写，避免把不同数据库条件误当成同义查询。"""
    canonical = json.dumps(
        parameters, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(canonical.encode("utf8")).hexdigest()


class CacheUnavailable(Exception):
    """内部控制流，隔离缓存故障与真实数据库/业务异常，不能把后者当成空值。"""


class CacheAside:
    def __init__(self, redis_provider, settings, metrics):
        # 使用 provider 获取当前连接池，便于真实故障测试替换连接而不篡改 Redis 数据。
        self.redis_provider, self.settings, self.metrics = redis_provider, settings, metrics
        self.origin_slots = asyncio.Semaphore(settings.origin_concurrency)
        self.redis_disabled_until = 0.0

    def store(self):
        return RedisJsonStore(
            self.redis_provider(),
            self.settings.cache_namespace,
            self.settings.data_version,
            self.settings.cache_detail_ttl,
        )

    def key(self, scope, parameters):
        return self.store().key(scope, query_hash(parameters))

    def ttl(self, base: int, negative: bool = False) -> int:
        # 空值始终落在 30～60 秒；Session 与限流窗口不调用此策略。
        if negative:
            return random.randint(30, self.settings.cache_negative_ttl)
        return max(
            1, round(base * random.uniform(1 - self.settings.cache_jitter, 1 + self.settings.cache_jitter))
        )

    def _event(self, name, scope, error_type=None):
        self.metrics.inc(name)
        logger.info(
            "cache_event",
            extra={
                "request_id": request_id_context.get(),
                "cache_scope": scope,
                "cache_event": name,
                "error_type": error_type,
            },
        )

    async def _redis(self, operation, scope):
        started = time.perf_counter()
        try:
            # 单次命令外层有明确截止时间，不跟随连接池默认重试无限等待。
            async with asyncio.timeout(self.settings.cache_redis_timeout):
                return await operation()
        except (RedisError, DependencyUnavailable, TimeoutError, ValueError) as exc:
            self.redis_disabled_until = time.monotonic() + self.settings.cache_breaker_seconds
            self._event("cache.error", scope, type(exc).__name__)
            raise CacheUnavailable() from exc
        finally:
            self.metrics.observe("redis.ms", (time.perf_counter() - started) * 1000)

    async def direct(self, loader: Callable[[], Awaitable[Any]]):
        """所有公共回源共用并发闸门，关闭缓存和故障降级也不能绕过它。"""
        try:
            await asyncio.wait_for(self.origin_slots.acquire(), self.settings.origin_wait_seconds)
        except TimeoutError as exc:
            self._event("origin.rejected", "origin", "capacity_exhausted")
            raise HTTPException(503, "查询繁忙，请稍后重试", headers={"Retry-After": "1"}) from exc
        started = time.perf_counter()
        self.metrics.inc("origin.loads")
        try:
            async with asyncio.timeout(self.settings.cache_load_timeout):
                return await loader()
        finally:
            self.metrics.observe("origin.ms", (time.perf_counter() - started) * 1000)
            self.origin_slots.release()

    async def _degraded(self, loader, scope):
        cache_outcomes.set({**(cache_outcomes.get() or {}), scope: "degraded"})
        self._event("cache.degraded", scope)
        return await self.direct(loader)

    def _hit(self, read, scope):
        cache_outcomes.set({**(cache_outcomes.get() or {}), scope: "hit"})
        if read.value is None:
            self._event("cache.negative_hit", scope)
            raise HTTPException(404, "实体不存在")
        self.metrics.inc("cache.hit")
        self.metrics.inc(f"cache.{scope}.hit")
        return read.value

    async def _release(self, lock_key, token, scope):
        try:
            result = await self._redis(
                lambda: self.redis_provider().eval(RELEASE_LOCK, 1, lock_key, token), scope
            )
            if not result:
                self._event("lock.owner_lost", scope)
        except CacheUnavailable:
            # 解锁失败依赖租约自行过期，不覆盖原本的业务错误或取消异常。
            pass

    async def _rebuild(self, scope, digest, loader, base_ttl, negative, lock_key=None, token=None, cache_if=None):
        missing = False
        try:
            value = await self.direct(loader)
        except HTTPException as exc:
            # 仅显式启用负缓存的公共实体点查可以缓存 404；超时/权限/连接异常继续向外传播。
            if exc.status_code != 404 or not negative:
                raise
            value, missing = None, True
        if not missing and cache_if is not None and not cache_if(value):
            return value
        ttl = self.ttl(base_ttl, missing)
        try:
            if lock_key:
                payload = json.dumps(value, ensure_ascii=False, allow_nan=False)
                filled = await self._redis(
                    lambda: self.redis_provider().eval(
                        FILL_IF_OWNER, 2, lock_key, self.store().key(scope, digest), token, payload, ttl
                    ),
                    scope,
                )
                if not filled:
                    # 租约已失效：本次读取仍可返回，但旧持有者绝不覆盖新持有者的缓存。
                    self._event("lock.stale_fill_blocked", scope)
                else:
                    self.metrics.inc("cache.rebuilds")
            else:
                await self._redis(lambda: self.store().set_json(scope, digest, value, ttl), scope)
                self.metrics.inc("cache.rebuilds")
        except CacheUnavailable:
            # 数据库已经成功读取：回填失败不使低成本公共请求丢失有效结果。
            self._event("cache.fill_failed", scope)
        if missing:
            raise HTTPException(404, "实体不存在")
        return value

    async def get(self, scope, parameters, loader, base_ttl=None, negative=False, *, cache_if=None):
        # ContextVar 使用复制而非原地改 dict，异步请求之间不会共享命中状态。
        cache_outcomes.set({**(cache_outcomes.get() or {}), scope: "miss"})
        if not self.settings.cache_enabled:
            return await self.direct(loader)
        if time.monotonic() < self.redis_disabled_until:
            return await self._degraded(loader, scope)
        digest = query_hash(parameters)
        base_ttl = self.settings.cache_detail_ttl if base_ttl is None else base_ttl
        try:
            read = await self._redis(lambda: self.store().get_json(scope, digest), scope)
            if read.hit:
                self.metrics.inc("cache.initial_negative_hit" if read.value is None else "cache.initial_hit")
                return self._hit(read, scope)
            self.metrics.inc("cache.miss")
            self.metrics.inc(f"cache.{scope}.miss")
            if not self.settings.cache_mutex_enabled:
                return await self._rebuild(scope, digest, loader, base_ttl, negative, cache_if=cache_if)
            lock_key = self.store().key(scope, digest) + ":lock"
            started = time.monotonic()
            deadline = started + self.settings.cache_wait_seconds
            attempts = 0
            wait_ended = None
            try:
                while True:
                    token = secrets.token_hex(24)
                    acquired = await self._redis(
                        lambda token=token: self.redis_provider().set(
                            lock_key, token, nx=True, px=self.settings.cache_lock_ms
                        ),
                        scope,
                    )
                    if acquired:
                        wait_ended = time.monotonic()
                        self.metrics.inc("lock.acquired")
                        try:
                            # Double Check：前一个持有者可能刚好在我获取锁之前完成了回填。
                            read = await self._redis(lambda: self.store().get_json(scope, digest), scope)
                            if read.hit:
                                return self._hit(read, scope)
                            return await self._rebuild(
                                scope, digest, loader, base_ttl, negative, lock_key, token, cache_if
                            )
                        finally:
                            # shield 使请求取消时仍尝试安全释放；租约是进程崩溃后的最终兜底。
                            await asyncio.shield(self._release(lock_key, token, scope))
                    self.metrics.inc("lock.contended")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        self._event("lock.wait_timeout", scope)
                        raise HTTPException(503, "热点数据重建中，请稍后重试", headers={"Retry-After": "1"})
                    await asyncio.sleep(
                        min(remaining, min(0.015 * 1.5 ** min(attempts, 5), 0.08) + random.uniform(0, 0.01))
                    )
                    attempts += 1
                    read = await self._redis(lambda: self.store().get_json(scope, digest), scope)
                    if read.hit:
                        return self._hit(read, scope)
            finally:
                self.metrics.observe("lock.wait_ms", ((wait_ended or time.monotonic()) - started) * 1000)
        except CacheUnavailable:
            return await self._degraded(loader, scope)
