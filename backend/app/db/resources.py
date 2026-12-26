import asyncio
import logging

from neo4j import READ_ACCESS, AsyncGraphDatabase, Query
from redis.asyncio import ConnectionPool, Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.core.metrics import Metrics
from app.rag.service import RagService
from app.services.cache import CacheAside
from app.services.limiter import RateLimiter

logger = logging.getLogger("edugraph")


class Resources:
    """每进程只建立一组有容量上限的池，生命周期由 FastAPI lifespan 管理。

    业务缓存、限流、回源闸门及计数器在请求间复用；多 Worker 时这些本地状态并不共享。
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self.metrics = Metrics()
        self.mysql = create_async_engine(
            settings.mysql_url,
            pool_size=5,
            max_overflow=5,
            pool_pre_ping=True,
            pool_recycle=1800,
            connect_args={
                "connect_timeout": settings.db_timeout_seconds,
                "init_command": "SET time_zone = '+00:00'",
            },
        )
        self.sessions = async_sessionmaker(self.mysql, expire_on_commit=False)
        self.graph = AsyncGraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_user, settings.neo4j_password.get_secret_value()),
            max_connection_pool_size=10,
            connection_timeout=settings.db_timeout_seconds,
            connection_acquisition_timeout=settings.db_timeout_seconds,
            max_transaction_retry_time=3,
        )
        self.redis_pool = ConnectionPool(
            host=settings.redis_host,
            port=settings.redis_port,
            db=settings.redis_db,
            password=settings.redis_password.get_secret_value(),
            max_connections=settings.redis_pool_size,
            socket_connect_timeout=settings.cache_redis_timeout,
            socket_timeout=settings.cache_redis_timeout,
            retry_on_timeout=False,
            decode_responses=True,
        )
        self.redis = Redis(connection_pool=self.redis_pool)
        # 缓存服务跨请求复用计数器、回源信号量和短暂故障退避，不为每个请求重新创建。
        self.cache = CacheAside(lambda: self.redis, settings, self.metrics)
        self.limiter = RateLimiter(lambda: self.redis, settings, self.metrics)
        self.rag = RagService(self)

    async def close(self) -> None:
        await self.rag.close()
        await asyncio.gather(self.mysql.dispose(), self.graph.close(), self.redis.aclose())
        await self.redis_pool.aclose()

    async def readiness(self) -> dict[str, dict]:
        async def mysql():
            async with self.mysql.connect() as conn:
                await conn.execute(text("SELECT 1"))

        async def neo4j():
            async with self.graph.session(
                database=self.settings.neo4j_database, default_access_mode=READ_ACCESS
            ) as session:
                result = await session.run(Query("RETURN 1 AS ok", timeout=self.settings.db_timeout_seconds))
                await result.consume()

        async def redis():
            await self.redis.ping()

        async def check(name, operation):
            try:
                async with asyncio.timeout(self.settings.db_timeout_seconds + 1):
                    await operation()
                return name, {"status": "up"}
            except Exception as exc:
                logger.warning(
                    "dependency_unavailable", extra={"dependency": name, "error_type": type(exc).__name__}
                )
                return name, {"status": "down", "error": "connection_failed"}

        return dict(await asyncio.gather(check("mysql", mysql), check("neo4j", neo4j), check("redis", redis)))
