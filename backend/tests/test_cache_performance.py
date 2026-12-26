"""真实 Redis/Neo4j 验收；受控延迟只用于制造竞态，不拿它生成业务性能收益。"""

import asyncio
import json
import socket
import time
import uuid

import httpx
import pytest
from fastapi import HTTPException
from redis.asyncio import Redis

from app.core.metrics import Metrics
from app.main import app
from app.repositories.catalog import CatalogRepository
from app.services.cache import FILL_IF_OWNER, RELEASE_LOCK, CacheAside, query_hash
from app.services.catalog import CatalogService
from app.services.limiter import RateLimiter


@pytest.fixture
def cache(resources):
    # 每项测试使用独立前缀；配置副本避免 TTL/故障注入影响其他测试或正在运行的服务。
    settings = resources.settings.model_copy(
        update={
            "cache_namespace": resources.settings.cache_namespace + ":" + uuid.uuid4().hex[:8],
            "cache_wait_seconds": 0.6,
        }
    )
    return CacheAside(lambda: resources.redis, settings, Metrics())


def service(resources, cache):
    return CatalogService(
        CatalogRepository(resources.graph, resources.settings.neo4j_database, metrics=cache.metrics), cache
    )


async def identifier(resources):
    rows = await CatalogRepository(resources.graph, resources.settings.neo4j_database).page(
        "University", limit=1
    )
    return rows["items"][0]["entity_id"]


async def test_cache_real_entity_result_equal_on_off_and_hit(resources, cache):
    svc = service(resources, cache)
    uid = await identifier(resources)
    cache.settings.cache_enabled = False
    baseline = await svc.university(uid)
    cache.settings.cache_enabled = True
    cold = await svc.university(uid)
    count = cache.metrics.counters["neo4j.queries"]
    warm = await svc.university(uid)
    assert baseline == cold == warm
    assert cache.metrics.counters["neo4j.queries"] == count == 2
    assert cache.metrics.counters["cache.hit"] == 1


async def test_negative_cache_404_has_one_real_origin(resources, cache):
    uid = str(uuid.uuid4())
    svc = service(resources, cache)
    for _ in range(4):
        with pytest.raises(HTTPException) as error:
            await svc.university(uid)
        assert error.value.status_code == 404
    assert cache.metrics.counters["neo4j.queries"] == 1
    assert cache.metrics.counters["cache.negative_hit"] == 3
    ttl = await resources.redis.ttl(
        cache.key("detail-university", {"entity_id": uid, "catalog_schema": "browse-v2"})
    )
    assert 29 <= ttl <= 60


def test_ttl_ranges_and_key_canonicalization(cache):
    assert query_hash({"b": 2, "a": {"z": None, "x": ""}}) == query_hash({"a": {"x": "", "z": None}, "b": 2})
    assert query_hash({"depth": 1}) != query_hash({"depth": 2})
    for _ in range(100):
        assert 1440 <= cache.ttl(1800) <= 2160
        assert 30 <= cache.ttl(1800, negative=True) <= 60
    assert cache.key("scores", {"limit": 20}) != cache.key("scores", {"limit": 50})
    other = CacheAside(
        cache.redis_provider, cache.settings.model_copy(update={"data_version": "next"}), Metrics()
    )
    assert cache.key("options", {}) != other.key("options", {})


@pytest.mark.parametrize("expired", [False, True])
async def test_real_hot_miss_or_expiry_has_one_origin(resources, cache, expired):
    svc = service(resources, cache)
    uid = await identifier(resources)
    if expired:
        await svc.university(uid)
        await resources.redis.pexpire(
            cache.key("detail-university", {"entity_id": uid, "catalog_schema": "browse-v2"}), 25
        )
        await asyncio.sleep(0.04)
    before = cache.metrics.counters["neo4j.queries"]
    results = await asyncio.gather(*(svc.university(uid) for _ in range(20)))
    assert all(value == results[0] for value in results)
    assert cache.metrics.counters["neo4j.queries"] - before == 1


async def test_safe_unlock_and_stale_owner_cannot_fill_or_delete(resources, cache):
    key = cache.key("options", {})
    lock = key + ":lock"
    await resources.redis.set(lock, "old-test-owner", px=25)
    await asyncio.sleep(0.04)
    assert await resources.redis.set(lock, "new-test-owner", nx=True, px=1000)
    assert await resources.redis.eval(RELEASE_LOCK, 1, lock, "old-test-owner") == 0
    assert await resources.redis.eval(FILL_IF_OWNER, 2, lock, key, "old-test-owner", '"old"', 30) == 0
    assert await resources.redis.get(lock) == "new-test-owner"
    assert await resources.redis.get(key) is None
    assert await resources.redis.eval(RELEASE_LOCK, 1, lock, "new-test-owner") == 1


async def test_rebuild_lost_lease_returns_result_without_stale_fill(resources, cache):
    params = {"test": "lease-loss"}
    key = cache.key("options", params)

    async def load():
        # 模拟暂停过久后旧任务恢复；真实 Redis 已由另一个持有者接管。
        await resources.redis.set(key + ":lock", "replacement-test-owner", px=1000)
        await resources.redis.set(key, json.dumps({"new": True}), ex=30)
        return {"old": True}

    assert await cache.get("options", params, load) == {"old": True}
    assert json.loads(await resources.redis.get(key)) == {"new": True}
    assert await resources.redis.get(key + ":lock") == "replacement-test-owner"
    assert cache.metrics.counters["lock.stale_fill_blocked"] == 1


@pytest.mark.parametrize("failure", ["exception", "cancel"])
async def test_owner_exception_and_cancellation_release_real_lock(resources, cache, failure):
    entered = asyncio.Event()
    params = {"case": failure}

    async def load():
        entered.set()
        if failure == "exception":
            raise RuntimeError("controlled-test-failure")
        await asyncio.Event().wait()

    task = asyncio.create_task(cache.get("options", params, load))
    await entered.wait()
    if failure == "cancel":
        task.cancel()
    with pytest.raises(RuntimeError if failure == "exception" else asyncio.CancelledError):
        await task
    await asyncio.sleep(0.02)
    assert await resources.redis.get(cache.key("options", params) + ":lock") is None

    async def recovered():
        return {"ok": True}

    assert await cache.get("options", params, recovered) == {"ok": True}


async def test_crashed_owner_lease_expires_and_waiter_recovers(resources, cache):
    params = {"case": "crash"}
    await resources.redis.set(cache.key("options", params) + ":lock", "crashed-test-owner", px=60)

    async def load():
        return {"recovered": True}

    assert await cache.get("options", params, load) == {"recovered": True}
    assert cache.metrics.counters["lock.contended"] > 0


async def test_bounded_wait_does_not_rebuild_behind_owner(resources, cache):
    params = {"case": "wait-timeout"}
    cache.settings.cache_wait_seconds = 0.08
    await resources.redis.set(cache.key("options", params) + ":lock", "slow-test-owner", px=3000)

    async def forbidden():
        pytest.fail("等待超时不能绕过其他持有者直接回源")

    started = time.monotonic()
    with pytest.raises(HTTPException) as error:
        await cache.get("options", params, forbidden)
    assert error.value.status_code == 503 and time.monotonic() - started < 0.6
    assert cache.metrics.counters["origin.loads"] == 0


@pytest.mark.parametrize("error", [TimeoutError, RuntimeError])
async def test_origin_errors_are_not_negative_cached(resources, cache, error):
    params = {"case": error.__name__}

    async def failed():
        raise error("controlled-database-error")

    for _ in range(2):
        with pytest.raises(error):
            await cache.get("options", params, failed, negative=True)
    assert cache.metrics.counters["origin.loads"] == 2
    assert await resources.redis.get(cache.key("options", params)) is None


async def test_real_redis_outage_bounded_origin_and_recovery(resources, cache):
    real = resources.redis
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        broken = Redis(host="127.0.0.1", port=reserved.getsockname()[1], socket_connect_timeout=0.05)
        cache.redis_provider = lambda: broken
        cache.origin_slots = asyncio.Semaphore(2)
        cache.settings.origin_wait_seconds = 0.03
        active = peak = 0

        async def load():
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            try:
                await asyncio.sleep(0.08)
                return {"ok": True}
            finally:
                active -= 1

        try:
            result = await asyncio.gather(
                *(cache.get("options", {"i": i}, load) for i in range(12)), return_exceptions=True
            )
            assert peak <= 2
            assert any(isinstance(r, HTTPException) and r.status_code == 503 for r in result)
            assert any(r == {"ok": True} for r in result)
            assert cache.metrics.counters["cache.degraded"] == 12
        finally:
            await broken.aclose()
        cache.redis_provider = lambda: real
        cache.redis_disabled_until = 0

        async def recovered():
            return {"redis_recovered": True}

        await cache.get("options", {}, recovered)
        assert (await cache.store().get_json("options", query_hash({}))).hit


async def test_corrupt_json_falls_back_without_negative_cache(resources, cache):
    await resources.redis.set(cache.key("options", {}), "{broken-json", ex=30)

    async def load():
        return {"real": True}

    assert await cache.get("options", {}, load) == {"real": True}
    assert cache.metrics.counters["cache.error"] == 1


async def test_lua_rate_limit_atomicity_and_window_recovery(resources, cache):
    limiter = RateLimiter(lambda: resources.redis, cache.settings, cache.metrics)
    identity = "test:" + uuid.uuid4().hex

    async def check():
        try:
            await limiter.check("public", identity, limit=7, window=0.15)
            return 200
        except HTTPException as exc:
            assert exc.headers["Retry-After"] == "1"
            return exc.status_code

    result = await asyncio.gather(*(check() for _ in range(25)))
    assert result.count(200) == 7 and result.count(429) == 18
    assert 0 < await resources.redis.pttl(limiter.key("public", identity)) <= 150
    await asyncio.sleep(0.18)
    assert await check() == 200


async def test_http_invalid_input_local_metrics_and_forwarded_ip():
    async with app.router.lifespan_context(app):
        r = app.state.resources
        r.settings = r.settings.model_copy()
        r.limiter.settings = r.settings
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as client:
            before = r.metrics.counters["origin.loads"]
            assert (await client.get("/api/v1/universities/not-a-uuid")).status_code == 422
            assert r.metrics.counters["origin.loads"] == before
            assert (await client.get("/internal/metrics")).status_code == 200
            # 即使伪造转发 IP，本机访问仍使用 TCP 对端身份；额外 IP 不会获得新限额。
            r.settings.rate_graph_limit = 1
            r.settings.rate_limit_namespace += ":" + uuid.uuid4().hex[:8]
            path = "/api/v1/entities/resolve?q=test"
            assert (await client.get(path, headers={"X-Forwarded-For": "198.51.100.1"})).status_code == 200
            denied = await client.get(path, headers={"X-Forwarded-For": "198.51.100.2"})
            assert denied.status_code == 429 and int(denied.headers["Retry-After"]) >= 1
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("203.0.113.1", 99)), base_url="http://127.0.0.1"
        ) as outsider:
            assert (await outsider.get("/internal/metrics")).status_code == 403


async def test_http_redis_outage_public_degrades_graph_fails_closed():
    async with app.router.lifespan_context(app):
        r = app.state.resources
        # 配置副本避免故障/限流测试修改全局缓存的 Settings 实例。
        r.settings = r.settings.model_copy()
        real = r.redis
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            broken = Redis(host="127.0.0.1", port=reserved.getsockname()[1], socket_connect_timeout=0.05)
            r.redis = broken
            try:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
                ) as client:
                    # 公共目录有真实 Neo4j 数据返回；高成本图谱请求在查询数据库前失败关闭。
                    assert (await client.get("/api/v1/regions")).status_code == 200
                    before = r.metrics.counters["neo4j.queries"]
                    response = await client.get("/api/v1/entities/resolve?q=test")
                    assert response.status_code == 503
                    assert r.metrics.counters["neo4j.queries"] == before
                    assert (await client.get("/api/v1/favorites")).status_code == 401
            finally:
                r.redis = real
                await broken.aclose()


async def test_http_all_cached_contracts_equal_and_warm_avoids_neo4j():
    """同一应用只切换配置开关，校验完整响应数据，不能靠裁剪字段获得缓存收益。"""
    async with app.router.lifespan_context(app):
        r = app.state.resources
        r.settings = r.settings.model_copy()
        r.cache.settings = r.settings
        r.limiter.settings = r.settings
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as client:
            school = (await client.get("/api/v1/universities")).json()["data"]["items"][0]
            major = (await client.get("/api/v1/majors")).json()["data"]["items"][0]
            coverage = (await client.get("/api/v1/scores/coverage")).json()["data"]["items"][0]
            cases = [
                ("/api/v1/universities/" + school["entity_id"], {}),
                ("/api/v1/universities/" + school["entity_id"] + "/majors", {}),
                ("/api/v1/majors/" + major["entity_id"], {}),
                ("/api/v1/majors/" + major["entity_id"] + "/universities", {}),
                ("/api/v1/regions", {}),
                ("/api/v1/scores/coverage", {}),
                ("/api/v1/graph/neighbors", {"entity_id": school["entity_id"], "depth": 1}),
                (
                    "/api/v1/scores",
                    {
                        k: coverage[k]
                        for k in (
                            "university_id",
                            "province_id",
                            "year",
                            "category",
                            "batch",
                            "enrollment_type",
                        )
                    },
                ),
            ]
            r.settings.cache_enabled = False
            baseline = [(await client.get(path, params=params)).json()["data"] for path, params in cases]
            r.settings.cache_enabled = True
            cold = [(await client.get(path, params=params)).json()["data"] for path, params in cases]
            before = r.metrics.counters["neo4j.queries"]
            warm = [(await client.get(path, params=params)).json()["data"] for path, params in cases]
            assert baseline == cold == warm
            assert r.metrics.counters["neo4j.queries"] == before


async def test_authenticated_rate_identity_isolated_between_users():
    from sqlalchemy import delete

    from app.models import AppUser
    from app.services.auth import session_key

    async with app.router.lifespan_context(app):
        r = app.state.resources
        r.limiter.settings = r.settings.model_copy(
            update={
                "rate_graph_limit": 1,
                "rate_limit_namespace": r.settings.rate_limit_namespace + ":" + uuid.uuid4().hex[:8],
            }
        )
        ids = []
        tokens = []
        try:
            for _ in range(2):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://127.0.0.1",
                    headers={"Origin": "http://127.0.0.1:5173"},
                ) as client:
                    username = "phase2-" + uuid.uuid4().hex
                    credentials = {"username": username, "password": "Valid-Test-12345"}
                    registered = await client.post("/api/v1/auth/register", json=credentials)
                    assert registered.status_code == 200
                    ids.append(int(registered.json()["data"]["id"]))
                    assert (await client.post("/api/v1/auth/login", json=credentials)).status_code == 200
                    tokens.append(client.cookies.get("eg_session"))
                    assert (await client.get("/api/v1/entities/resolve?q=test")).status_code == 200
                    assert (await client.get("/api/v1/entities/resolve?q=test")).status_code == 429
        finally:
            for token in tokens:
                await r.redis.delete(session_key(token))
            async with r.sessions.begin() as db:
                await db.execute(delete(AppUser).where(AppUser.id.in_(ids)))
