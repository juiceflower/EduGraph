"""Redis ZSet + Lua 滑动窗口：单脚本完成清理、判断、记账与 TTL。"""

import asyncio
import hashlib
import logging
import math
import secrets
import time

from fastapi import HTTPException, Request
from redis.exceptions import RedisError

from app.core.errors import DependencyUnavailable
from app.core.metrics import request_id_context
from app.services.auth import COOKIE, AuthService

logger = logging.getLogger("edugraph")

SLIDING_WINDOW = """
local clock = redis.call('TIME')
local now = tonumber(clock[1]) * 1000 + math.floor(tonumber(clock[2]) / 1000)
local window = tonumber(ARGV[1])
local quota = tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window)
local count = redis.call('ZCARD', KEYS[1])
if count >= quota then
    local first = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
    return {0, 0, math.max(1, tonumber(first[2]) + window - now)}
end
redis.call('ZADD', KEYS[1], now, ARGV[3])
redis.call('PEXPIRE', KEYS[1], window)
return {1, quota - count - 1, 0}
"""


class RateLimiter:
    def __init__(self, redis_provider, settings, metrics):
        self.redis_provider, self.settings, self.metrics = redis_provider, settings, metrics

    def key(self, scope, identity):
        # 身份来自可信 Session 或直连 IP，先哈希；不包含原 Token、用户名或私人问题。
        hashed = hashlib.sha256(identity.encode("utf8")).hexdigest()
        return f"{self.settings.rate_limit_namespace}:{scope}:{hashed}"

    async def check(self, scope, identity, *, limit=None, window=None, fail_closed=True):
        if not self.settings.rate_limit_enabled:
            return
        limit = limit if limit is not None else getattr(self.settings, f"rate_{scope}_limit")
        window = self.settings.rate_window_seconds if window is None else window
        started = time.perf_counter()
        try:
            async with asyncio.timeout(self.settings.cache_redis_timeout):
                allowed, remaining, retry_ms = await self.redis_provider().eval(
                    SLIDING_WINDOW,
                    1,
                    self.key(scope, identity),
                    round(window * 1000),
                    limit,
                    secrets.token_hex(20),
                )
        except (RedisError, TimeoutError) as exc:
            self.metrics.inc("limit.error")
            logger.warning(
                "limit_unavailable",
                extra={
                    "request_id": request_id_context.get(),
                    "error_type": type(exc).__name__,
                    "limit_scope": scope,
                },
            )
            if fail_closed:
                # 登录和图谱等高成本路径不允许无保护执行；公共低成本查询仍经过回源并发闸门。
                raise DependencyUnavailable("rate_limiter") from exc
            self.metrics.inc("limit.degraded")
            return
        finally:
            self.metrics.observe("limit.ms", (time.perf_counter() - started) * 1000)
        if not allowed:
            self.metrics.inc("limit.rejected")
            logger.info(
                "limit_rejected", extra={"request_id": request_id_context.get(), "limit_scope": scope}
            )
            raise HTTPException(
                429,
                "访问过于频繁，请稍后重试",
                headers={"Retry-After": str(max(1, math.ceil(retry_ms / 1000)))},
            )
        self.metrics.inc("limit.allowed")
        return remaining


def rate_policy(scope: str, fail_closed: bool = True):
    """路由依赖只负责身份和策略选择，Lua/Redis 细节留在服务中。"""

    async def enforce(request: Request):
        resources = request.app.state.resources
        if not resources.settings.rate_limit_enabled:
            return
        # 不读取任意 X-Forwarded-For；应用启动关闭 Uvicorn 自动代理头信任。
        identity = "ip:" + (request.client.host if request.client else "unknown")
        if scope not in ("login", "register") and request.cookies.get(COOKIE):
            try:
                user = await AuthService(resources).current(request.cookies[COOKIE])
                identity = f"user:{user.id}"
            except HTTPException as exc:
                if exc.status_code != 401:
                    raise
                # 过期 Cookie 不提升权限；公共资源按匿名限流，私人接口仍由认证依赖拒绝。
        await resources.limiter.check(scope, identity, fail_closed=fail_closed)

    return enforce
