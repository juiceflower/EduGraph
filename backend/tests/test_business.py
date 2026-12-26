import uuid

import httpx
import pytest
from sqlalchemy import delete, select

from app.main import app
from app.models import AppUser, Favorite, SearchHistory
from app.services.auth import session_key


@pytest.fixture
async def client():
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Origin": "http://127.0.0.1:5173"},
        ) as client,
    ):
        yield client


async def user(client):
    name = "phase12-" + uuid.uuid4().hex
    payload = {"username": name, "password": "Valid-Test-12345", "email": name + "@example.test"}
    assert (await client.post("/api/v1/auth/register", json=payload)).status_code == 200
    assert (
        await client.post("/api/v1/auth/login", json={k: payload[k] for k in ("username", "password")})
    ).status_code == 200
    return payload


async def cleanup(client, names):
    r = app.state.resources
    for cookie in client.cookies.jar:
        if cookie.name == "eg_session":
            await r.redis.delete(session_key(cookie.value))
    async with r.sessions.begin() as db:
        ids = (await db.scalars(select(AppUser.id).where(AppUser.username.in_(names)))).all()
        await db.execute(delete(Favorite).where(Favorite.user_id.in_(ids)))
        await db.execute(delete(SearchHistory).where(SearchHistory.user_id.in_(ids)))
        await db.execute(delete(AppUser).where(AppUser.id.in_(ids)))


async def test_auth_session_hash_origin_logout_and_expiry(client):
    p = await user(client)
    try:
        async with app.state.resources.sessions() as db:
            u = (await db.scalars(select(AppUser).where(AppUser.username == p["username"]))).one()
            assert u.password_hash.startswith("$argon2id$") and p["password"] not in u.password_hash
        assert (await client.post("/api/v1/auth/register", json=p)).status_code == 409
        assert (
            await client.post(
                "/api/v1/auth/login", json={"username": p["username"], "password": "wrong-password"}
            )
        ).status_code == 401
        token = client.cookies.get("eg_session")
        assert (
            await client.post("/api/v1/auth/logout", headers={"Origin": "https://evil.test"})
        ).status_code == 403
        assert (await client.get("/api/v1/auth/me")).status_code == 200
        assert (await client.post("/api/v1/auth/logout")).status_code == 200
        client.cookies.set("eg_session", token, domain="testserver.local", path="/")
        assert (await client.get("/api/v1/favorites")).status_code == 401
        await client.post("/api/v1/auth/login", json={"username": p["username"], "password": p["password"]})
        token = client.cookies.get("eg_session")
        await app.state.resources.redis.expire(session_key(token), 0)
        assert (await client.get("/api/v1/search-history")).status_code == 401
    finally:
        await cleanup(client, [p["username"]])


async def test_private_isolation_and_idempotent_favorites(client):
    a = await user(client)
    names = [a["username"]]
    try:
        school = (await client.get("/api/v1/universities", params={"q": "北京大学"})).json()["data"]["items"][
            0
        ]
        identifier = school["entity_id"]
        for _ in range(2):
            assert (await client.post("/api/v1/favorites", json={"entity_id": identifier})).status_code == 200
        assert len((await client.get("/api/v1/favorites")).json()["data"]["items"]) == 1
        assert (
            await client.post(
                "/api/v1/search-history",
                json={"query_text": "北京", "route": "universities", "filters": {"q": "北京"}},
            )
        ).status_code == 200
        await client.post("/api/v1/auth/logout")
        b = await user(client)
        names.append(b["username"])
        assert not (await client.get("/api/v1/favorites")).json()["data"]["items"]
        assert not (await client.get("/api/v1/search-history")).json()["data"]["items"]
        await client.delete("/api/v1/favorites/" + identifier)
        await client.delete("/api/v1/search-history")
        await client.post("/api/v1/auth/logout")
        await client.post("/api/v1/auth/login", json={"username": a["username"], "password": a["password"]})
        assert len((await client.get("/api/v1/favorites")).json()["data"]["items"]) == 1
        assert len((await client.get("/api/v1/search-history")).json()["data"]["items"]) == 1
        assert (
            await client.post("/api/v1/favorites", json={"entity_id": str(uuid.uuid4())})
        ).status_code == 404
        assert (
            await client.post("/api/v1/favorites", json={"entity_id": identifier, "user_id": 123})
        ).status_code == 422
    finally:
        await cleanup(client, names)


async def test_catalog_paging_filters_details_and_major_scopes(client):
    a = (await client.get("/api/v1/universities", params={"limit": 3})).json()["data"]
    b = (await client.get("/api/v1/universities", params={"limit": 3, "cursor": a["next_cursor"]})).json()[
        "data"
    ]
    assert not set(r["entity_id"] for r in a["items"]) & set(r["entity_id"] for r in b["items"])
    school = (await client.get("/api/v1/universities", params={"q": "北京大学"})).json()["data"]["items"][0]
    detail = (await client.get("/api/v1/universities/" + school["entity_id"])).json()["data"]
    assert detail["name"] == "北京大学" and detail["address"]
    regions = (await client.get("/api/v1/regions")).json()["data"]
    assert len([x for x in regions["regions"] if x["type"] == "Province"]) == 34
    filtered = (
        await client.get("/api/v1/universities", params={"province_id": detail["province_id"]})
    ).json()["data"]["items"]
    assert filtered and all(x["province_name"] == detail["province_name"] for x in filtered)
    assert (await client.get("/api/v1/universities", params={"limit": 51})).status_code == 422
    assert (await client.get("/api/v1/universities", params={"cursor": "bad"})).status_code == 422
    majors = (await client.get("/api/v1/majors")).json()["data"]["items"]
    assert majors
    major = (await client.get("/api/v1/majors/" + majors[0]["entity_id"])).json()["data"]
    assert major["type"] == "MajorConcept" and major["universities"]
    assert all(u["type"] == "University" for u in major["universities"])
    from app.repositories.catalog import CatalogRepository

    resources = app.state.resources
    repo = CatalogRepository(resources.graph, resources.settings.neo4j_database)
    rows = await repo._read(
        "MATCH (o:MajorOffering)-[:BELONGS_TO]->(:SubDiscipline)-[:BELONGS_TO]->(d:MainDiscipline) RETURN d.entity_id AS id,o.entity_id AS offering LIMIT 1",
        {},
    )
    assert rows
    filtered_major = await client.get(
        "/api/v1/majors", params={"kind": "MajorOffering", "discipline": rows[0]["id"], "limit": 50}
    )
    assert filtered_major.status_code == 200 and filtered_major.json()["data"]["items"]
    assert (await client.get("/api/v1/universities/" + major["entity_id"] + "/majors")).status_code == 404


async def test_graph_and_real_scores(client):
    uid = (await client.get("/api/v1/universities", params={"q": "北京大学"})).json()["data"]["items"][0][
        "entity_id"
    ]
    graph = (await client.get("/api/v1/graph/neighbors", params={"entity_id": uid, "depth": 2})).json()[
        "data"
    ]
    assert len(graph["nodes"]) <= 100 and len(graph["edges"]) <= 150 and graph["edges"]
    assert (
        await client.get("/api/v1/graph/neighbors", params={"entity_id": uid, "depth": 3})
    ).status_code == 422
    coverage = (await client.get("/api/v1/scores/coverage")).json()["data"]["items"]
    assert coverage
    c = next(c for c in coverage if c["year"] == 2022)
    params = {
        k: c[k] for k in ("university_id", "province_id", "year", "category", "batch", "enrollment_type")
    }
    result = await client.get("/api/v1/scores", params=params)
    assert result.status_code == 200
    rows = result.json()["data"]["items"]
    assert rows
    assert all(
        x["year"] == 2022 and x["category"] == c["category"] and x["batch"] == c["batch"] for x in rows
    )
    assert all("score" in x and "rank" in x and x["low_score_raw"] for x in rows)


async def test_login_rotates_token_and_secure_cookie_policy(client):
    p = await user(client)
    settings = app.state.settings
    previous = settings.env
    try:
        old = client.cookies.get("eg_session")
        settings.env = "production"
        response = await client.post(
            "/api/v1/auth/login", json={"username": p["username"], "password": p["password"]}
        )
        assert response.status_code == 200
        cookie = response.headers["set-cookie"].lower()
        assert all(x in cookie for x in ("httponly", "samesite=lax", "secure", "max-age=86400"))
        assert await app.state.resources.redis.get(session_key(old)) is None
        assert (await client.post("/api/v1/auth/register", json=p, headers={"Origin": ""})).status_code == 403
    finally:
        settings.env = previous
        await cleanup(client, [p["username"]])


async def test_redis_auth_outage_fails_closed(client):
    import socket

    from redis.asyncio import Redis

    p = await user(client)
    original = app.state.resources.redis
    try:
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            broken = Redis(host="127.0.0.1", port=reserved.getsockname()[1], socket_connect_timeout=0.2)
            app.state.resources.redis = broken
            try:
                response = await client.get("/api/v1/favorites")
                assert response.status_code == 503 and response.json()["code"] == "dependency_unavailable"
            finally:
                app.state.resources.redis = original
                await broken.aclose()
    finally:
        await cleanup(client, [p["username"]])


async def test_mysql_outage_is_sanitized(client):
    import socket

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    resources = app.state.resources
    original = resources.sessions
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        engine = create_async_engine(
            resources.settings.mysql_url.set(port=reserved.getsockname()[1]),
            connect_args={"connect_timeout": 0.2},
        )
        resources.sessions = async_sessionmaker(engine)
        try:
            response = await client.post(
                "/api/v1/auth/login", json={"username": "outage-check", "password": "Valid-Test-12345"}
            )
            assert response.status_code == 503
            assert response.json()["code"] == "dependency_unavailable"
            assert response.headers["x-request-id"] == response.json()["request_id"]
            assert resources.settings.mysql_password.get_secret_value() not in response.text
        finally:
            resources.sessions = original
            await engine.dispose()
