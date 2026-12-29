import os
import uuid

import pytest_asyncio

from app.core.config import get_settings
from app.db.resources import Resources


@pytest_asyncio.fixture(scope="session", loop_scope="session", autouse=True)
async def isolated_redis_namespaces():
    """测试只清理本轮 UUID 命名空间，绝不 FLUSHDB，也不扫描/删除真实 Session。"""
    prefix = "eg:pytest:" + uuid.uuid4().hex
    os.environ["EG_CACHE_NAMESPACE"] = prefix + ":cache:c2"
    os.environ["EG_RATE_LIMIT_NAMESPACE"] = prefix + ":ratelimit"
    os.environ["EG_RAG_CACHE_NAMESPACE"] = prefix + ":rag:c1"
    os.environ["EG_RAG_MEMORY_NAMESPACE"] = prefix + ":memory"
    get_settings.cache_clear()
    yield
    cleanup = Resources(get_settings())
    try:
        async for key in cleanup.redis.scan_iter(match=prefix + ":*", count=100):
            await cleanup.redis.delete(key)
    finally:
        await cleanup.close()
        get_settings.cache_clear()


@pytest_asyncio.fixture
async def resources():
    instance = Resources(get_settings())
    try:
        yield instance
    finally:
        await instance.close()
