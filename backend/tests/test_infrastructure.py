import asyncio
import socket
import uuid

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.errors import DependencyUnavailable
from app.db.cache import RedisJsonStore
from app.main import app
from app.models import AIConversation, AIMessage, AppUser, Favorite
from app.repositories.business import BusinessRepository

pytestmark = pytest.mark.integration


async def test_all_three_real_connections(resources):
    checks = await resources.readiness()
    assert all(v["status"] == "up" for v in checks.values()), checks


async def test_migration_has_six_tables_and_expected_unique_constraints(resources):
    async with resources.mysql.connect() as conn:

        def check(sync):
            i = inspect(sync)
            tables = set(i.get_table_names())
            assert tables == {
                "alembic_version",
                "app_user",
                "favorite",
                "search_history",
                "ai_conversation",
                "ai_message",
                "user_feedback",
                "user_memory_fact",
            }
            names = {x["name"] for x in i.get_unique_constraints("ai_message")}
            assert {"uq_message_request_role", "uq_message_conversation_seq"} <= names
            assert i.get_foreign_keys("favorite")

        await conn.run_sync(check)


async def test_sql_ownership_foreign_keys_and_message_idempotency(resources):
    # Disposable synthetic constraint fixtures, always rolled back in REAL MySQL.
    # This is not a migration of old users or a mock substitute for graph data.
    async with resources.sessions() as db:
        tx = await db.begin()
        try:
            a = AppUser(username="phase11-a-" + uuid.uuid4().hex, password_hash="test-only-no-login")
            b = AppUser(username="phase11-b-" + uuid.uuid4().hex, password_hash="test-only-no-login")
            db.add_all([a, b])
            await db.flush()
            ca = AIConversation(user_id=a.id, title="test-only")
            cb = AIConversation(user_id=b.id, title="test-only")
            db.add_all([ca, cb])
            await db.flush()
            m = AIMessage(
                conversation_id=ca.id,
                seq=1,
                role="user",
                content="test-only",
                request_id="same-request",
                data_version="test",
            )
            f = Favorite(
                user_id=a.id,
                entity_id="test-entity",
                entity_type="University",
                display_name_snapshot="test-only",
                data_version="test",
            )
            db.add_all([m, f])
            await db.flush()
            repo = BusinessRepository(db)
            assert await repo.message(a.id, m.id) is m
            assert await repo.message(b.id, m.id) is None
            assert await repo.conversation(b.id, ca.id) is None
            assert await repo.favorite(b.id, f.entity_id) is None
            with pytest.raises(IntegrityError):
                async with db.begin_nested():
                    db.add(
                        AIMessage(
                            conversation_id=ca.id,
                            seq=2,
                            role="user",
                            content="duplicate",
                            request_id="same-request",
                            data_version="test",
                        )
                    )
                    await db.flush()
            with pytest.raises(IntegrityError):
                async with db.begin_nested():
                    db.add(
                        AIMessage(
                            conversation_id=cb.id,
                            seq=1,
                            role="assistant",
                            content="wrong parent",
                            request_id="different",
                            parent_message_id=m.id,
                            data_version="test",
                        )
                    )
                    await db.flush()
            with pytest.raises(IntegrityError):
                async with db.begin_nested():
                    db.add(
                        Favorite(
                            user_id=a.id,
                            entity_id="test-entity",
                            entity_type="University",
                            display_name_snapshot="duplicate",
                            data_version="test",
                        )
                    )
                    await db.flush()
            with pytest.raises(IntegrityError):
                async with db.begin_nested():
                    db.add(
                        Favorite(
                            user_id=2**63 - 1,
                            entity_id="test-orphan",
                            entity_type="University",
                            display_name_snapshot="orphan",
                            data_version="test",
                        )
                    )
                    await db.flush()
            # Same request_id is legal in another conversation, not globally unique.
            db.add(
                AIMessage(
                    conversation_id=cb.id,
                    seq=1,
                    role="user",
                    content="other conversation",
                    request_id="same-request",
                    data_version="test",
                )
            )
            await db.flush()
            assert a.created_at is not None
        finally:
            await tx.rollback()
        assert not (await db.execute(select(AppUser).where(AppUser.id == a.id))).scalar_one_or_none()


async def test_real_redis_json_null_ttl_and_expiration(resources):
    s = get_settings()
    store = RedisJsonStore(resources.redis, s.redis_namespace, s.data_version, s.redis_default_ttl)
    key = uuid.uuid4().hex
    try:
        assert not (await store.get_json("phase11", key)).hit
        await store.set_json("phase11", key, {"学校": ["北京大学"], "n": 1}, ttl=2)
        assert (await store.get_json("phase11", key)).value["学校"] == ["北京大学"]
        assert 0 < await resources.redis.ttl(store.key("phase11", key)) <= 2
        await store.set_json("phase11", key, None, ttl=1)
        assert (await store.get_json("phase11", key)).hit
        assert (await store.get_json("phase11", key)).value is None
        await asyncio.sleep(1.15)
        assert not (await store.get_json("phase11", key)).hit
        with pytest.raises(ValueError):
            await store.set_json("phase11", key, "invalid ttl", ttl=0)
    finally:
        await store.delete("phase11", key)


async def test_real_connection_error_is_safe():
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        # Reserved but not listening: a real refused connection, no monkeypatch.
        redis = Redis(
            host="127.0.0.1", port=reserved.getsockname()[1], socket_connect_timeout=0.2, socket_timeout=0.2
        )
        try:
            store = RedisJsonStore(redis, "eg:v1", "test", 30)
            with pytest.raises(DependencyUnavailable, match="redis unavailable"):
                await store.get_json("phase11", "failure")
        finally:
            await redis.aclose()


async def test_real_asgi_health_openapi_request_ids_and_errors():
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        live = await client.get("/health/live", headers={"X-Request-ID": "phase11-test"})
        assert live.status_code == 200
        assert live.json()["request_id"] == live.headers["X-Request-ID"] == "phase11-test"
        ready = await client.get("/api/v1/health/ready")
        assert ready.status_code == 200
        assert all(x["status"] == "up" for x in ready.json()["data"]["dependencies"].values())
        assert (await client.get("/openapi.json")).json()["info"]["title"] == "EduGraph"
        missing = await client.get("/missing", headers={"X-Request-ID": "invalid/with/slashes"})
        assert missing.status_code == 404
        assert missing.json()["code"] == "http_404"
        assert missing.json()["request_id"] != "invalid/with/slashes"
