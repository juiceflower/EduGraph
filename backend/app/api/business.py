import asyncio
import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from redis.exceptions import RedisError

from app.api.dto import (
    EntityOutput,
    Envelope,
    GraphOutput,
    HistoryOutput,
    ItemsOutput,
    OptionsOutput,
    PageOutput,
    ScoreOutput,
    UserOutput,
)
from app.core.errors import DependencyUnavailable
from app.repositories.catalog import CatalogRepository
from app.services.auth import COOKIE, TTL, AuthService, current_user, session_key
from app.services.catalog import CatalogService
from app.services.limiter import rate_policy
from app.services.personal import PersonalService

router = APIRouter(prefix="/api/v1")
Limit = Annotated[int, Query(ge=1, le=50)]


def graph(request):
    r = request.app.state.resources
    return CatalogRepository(
        r.graph, r.settings.neo4j_database, r.settings.db_timeout_seconds, metrics=r.metrics
    )


def catalog(request):
    # 每请求创建轻量业务对象，但底层池、锁策略、并发闸门和指标复用应用级实例。
    return CatalogService(graph(request), request.app.state.resources.cache)


def ok(request, data):
    return {"code": "ok", "data": data, "request_id": request.state.request_id}


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    password: str = Field(min_length=10, max_length=128)


class Registration(Credentials):
    email: str | None = Field(default=None, max_length=254)

    @field_validator("email")
    @classmethod
    def email_valid(cls, value):
        value = value.strip().lower() if value else None
        if value and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("邮箱无效")
        return value or None


@router.post(
    "/auth/register",
    tags=["auth"],
    dependencies=[Depends(rate_policy("register"))],
    response_model=Envelope[UserOutput],
)
async def register(body: Registration, request: Request):
    return ok(
        request,
        await AuthService(request.app.state.resources).register(body.username, body.email, body.password),
    )


@router.post(
    "/auth/login",
    tags=["auth"],
    dependencies=[Depends(rate_policy("login"))],
    response_model=Envelope[UserOutput],
)
async def login(body: Credentials, request: Request, response: Response):
    token, user = await AuthService(request.app.state.resources).login(
        body.username, body.password, request.cookies.get(COOKIE)
    )
    response.set_cookie(
        COOKIE,
        token,
        max_age=TTL,
        httponly=True,
        samesite="lax",
        secure=request.app.state.settings.env != "development",
        path="/",
    )
    return ok(request, user)


@router.get("/auth/me", tags=["auth"], response_model=Envelope[UserOutput])
async def me(request: Request, user=Depends(current_user)):
    return ok(request, {"id": str(user.id), "username": user.username, "email": user.email})


@router.post("/auth/logout", tags=["auth"], response_model=Envelope[dict[str, bool]])
async def logout(request: Request, response: Response, user=Depends(current_user)):
    try:
        await request.app.state.resources.redis.delete(session_key(request.cookies[COOKIE]))
    except RedisError as exc:
        raise DependencyUnavailable("redis") from exc
    response.delete_cookie(COOKIE, path="/")
    return ok(request, {"logged_out": True})


@router.get(
    "/universities",
    tags=["catalog"],
    dependencies=[Depends(rate_policy("public", fail_closed=False))],
    response_model=Envelope[PageOutput[EntityOutput]],
)
async def universities(
    request: Request,
    q: str = Query("", max_length=100),
    province_id: str = "",
    city_id: str = "",
    honor: str = "",
    major_id: str = "",
    cursor: str = Query("", max_length=1024),
    limit: Limit = 20,
):
    return ok(
        request,
        await catalog(request).page(
            "University", q, province_id, city_id, honor, cursor=cursor, limit=limit, major_id=major_id
        ),
    )


@router.get(
    "/regions",
    tags=["catalog"],
    dependencies=[Depends(rate_policy("public", fail_closed=False))],
    response_model=Envelope[OptionsOutput],
)
async def regions(request: Request):
    return ok(request, await catalog(request).options())


@router.get(
    "/universities/{entity_id}",
    tags=["catalog"],
    dependencies=[Depends(rate_policy("public", fail_closed=False))],
    response_model=Envelope[EntityOutput],
)
async def university(entity_id: UUID, request: Request):
    return ok(request, await catalog(request).university(str(entity_id)))


@router.get(
    "/universities/{entity_id}/majors",
    tags=["catalog"],
    dependencies=[Depends(rate_policy("public", fail_closed=False))],
    response_model=Envelope[ItemsOutput[EntityOutput]],
)
async def university_majors(entity_id: UUID, request: Request):
    return ok(request, await catalog(request).university_majors(str(entity_id)))


@router.get(
    "/majors",
    tags=["catalog"],
    dependencies=[Depends(rate_policy("public", fail_closed=False))],
    response_model=Envelope[PageOutput[EntityOutput]],
)
async def majors(
    request: Request,
    q: str = Query("", max_length=100),
    kind: Literal["MajorConcept", "MajorOffering"] = "MajorConcept",
    degree: str = "",
    duration: str = "",
    discipline: str = "",
    university_id: str = "",
    cursor: str = Query("", max_length=1024),
    limit: Limit = 20,
):
    return ok(
        request,
        await catalog(request).page(
            kind,
            q,
            degree=degree,
            duration=duration,
            discipline=discipline,
            cursor=cursor,
            limit=limit,
            university_id=university_id,
        ),
    )


@router.get(
    "/majors/{entity_id}",
    tags=["catalog"],
    dependencies=[Depends(rate_policy("public", fail_closed=False))],
    response_model=Envelope[EntityOutput],
)
async def major(entity_id: UUID, request: Request):
    return ok(request, await catalog(request).major(str(entity_id)))


@router.get(
    "/majors/{entity_id}/universities",
    tags=["catalog"],
    dependencies=[Depends(rate_policy("public", fail_closed=False))],
    response_model=Envelope[ItemsOutput[EntityOutput]],
)
async def major_universities(entity_id: UUID, request: Request):
    return ok(request, await catalog(request).major_universities(str(entity_id)))


@router.get(
    "/entities/resolve",
    tags=["graph"],
    dependencies=[Depends(rate_policy("graph"))],
    response_model=Envelope[ItemsOutput[EntityOutput]],
)
async def resolve(request: Request, q: str = Query(min_length=1, max_length=100)):
    return ok(request, await catalog(request).resolve(q))


@router.get(
    "/graph/neighbors",
    tags=["graph"],
    dependencies=[Depends(rate_policy("graph"))],
    response_model=Envelope[GraphOutput],
)
async def neighbors(
    request: Request,
    entity_id: UUID,
    depth: int = Query(1, ge=1, le=2),
    relation: Literal["", "LOCATED_IN", "BELONGS_TO", "HAS_DISCIPLINE", "OFFERS", "INSTANCE_OF"] = "",
):
    async with asyncio.timeout(10):
        return ok(request, await catalog(request).neighbors(str(entity_id), depth, relation))


@router.get(
    "/scores/coverage",
    tags=["scores"],
    dependencies=[Depends(rate_policy("public", fail_closed=False))],
    response_model=Envelope[ItemsOutput[dict]],
)
async def coverage(request: Request, university_id: str = ""):
    return ok(request, await catalog(request).coverage(university_id))


@router.get(
    "/scores",
    tags=["scores"],
    dependencies=[Depends(rate_policy("public", fail_closed=False))],
    response_model=Envelope[PageOutput[ScoreOutput]],
)
async def scores(
    request: Request,
    university_id: UUID,
    province_id: UUID,
    category: str = Query(min_length=1, max_length=100),
    batch: str = Query(min_length=1, max_length=100),
    year: int | None = Query(None, ge=1900, le=2100),
    enrollment_type: str = "",
    cursor: str = Query("", max_length=64),
    limit: Limit = 50,
):
    return ok(
        request,
        await catalog(request).score_page(
            str(university_id), str(province_id), year, category, batch, enrollment_type, cursor, limit
        ),
    )


class FavoriteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_id: UUID


class HistoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query_text: str = Field(max_length=100)
    route: Literal["universities", "majors"]
    filters: dict[str, str] = Field(default_factory=dict, max_length=10)

    @field_validator("filters")
    @classmethod
    def filters_valid(cls, v):
        if any(
            k not in ("q", "province_id", "city_id", "honor", "kind", "degree", "duration", "discipline")
            or len(x) > 100
            for k, x in v.items()
        ):
            raise ValueError("无效搜索条件")
        return v


def personal(request):
    return PersonalService(request.app.state.resources, graph(request))


@router.get("/favorites", tags=["personal"], response_model=Envelope[PageOutput[EntityOutput]])
async def favorites(
    request: Request, user=Depends(current_user), before: int | None = Query(None, ge=1), limit: Limit = 20
):
    return ok(request, await personal(request).listing("favorites", user.id, before, limit))


@router.post("/favorites", tags=["personal"], response_model=Envelope[dict[str, bool]])
async def favorite(body: FavoriteInput, request: Request, user=Depends(current_user)):
    await personal(request).save(user.id, str(body.entity_id))
    return ok(request, {"saved": True})


@router.delete("/favorites/{entity_id}", tags=["personal"], response_model=Envelope[dict[str, bool]])
async def delete_favorite(entity_id: UUID, request: Request, user=Depends(current_user)):
    await personal(request).remove(user.id, str(entity_id))
    return ok(request, {"removed": True})


@router.post("/search-history", tags=["personal"], response_model=Envelope[dict[str, bool]])
async def add_history(body: HistoryInput, request: Request, user=Depends(current_user)):
    service = personal(request)
    await service.add_history(user.id, body)
    return ok(request, {"saved": True})


@router.get("/search-history", tags=["personal"], response_model=Envelope[PageOutput[HistoryOutput]])
async def history(
    request: Request, user=Depends(current_user), before: int | None = Query(None, ge=1), limit: Limit = 20
):
    return ok(request, await personal(request).listing("history", user.id, before, limit))


@router.delete("/search-history", tags=["personal"], response_model=Envelope[dict[str, bool]])
async def clear_history(request: Request, user=Depends(current_user)):
    await personal(request).clear(user.id)
    return ok(request, {"cleared": True})
