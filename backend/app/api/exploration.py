"""只读历史数据入口；复用已有连接池、公共限流和缓存保护。"""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from app.api.business import ok
from app.repositories.exploration import ExplorationRepository
from app.services.limiter import rate_policy

router = APIRouter(
    prefix="/api/v1", tags=["exploration"], dependencies=[Depends(rate_policy("public", fail_closed=False))]
)


def repo(request):
    r = request.app.state.resources
    return ExplorationRepository(
        r.graph, r.settings.neo4j_database, r.settings.db_timeout_seconds, metrics=r.metrics
    )


async def cached(request, scope, params, loader):
    return await request.app.state.resources.cache.get(
        scope, {"revision": "admissions-20261214", **params}, loader
    )


@router.get("/geography/provinces")
async def provinces(request: Request):
    return ok(request, {"items": await cached(request, "geography", {}, repo(request).provinces)})


@router.get("/geography/cities")
async def cities(request: Request, province_id: UUID):
    return ok(
        request,
        {
            "items": await cached(
                request,
                "geography-city",
                {"province": str(province_id)},
                lambda: repo(request).cities(str(province_id)),
            )
        },
    )


@router.get("/admissions/schools")
async def schools(request: Request, major: bool = False):
    return ok(
        request,
        {
            "items": await cached(
                request, "admission-schools", {"major": major}, lambda: repo(request).schools(major)
            )
        },
    )


@router.get("/admissions/offerings")
async def offerings(request: Request, university_id: UUID):
    return ok(
        request,
        {
            "items": await cached(
                request,
                "admission-offerings",
                {"uid": str(university_id)},
                lambda: repo(request).offerings(str(university_id)),
            )
        },
    )


@router.get("/admissions/conditions")
async def conditions(request: Request, university_id: UUID, offering_id: UUID | None = None):
    params = {"uid": str(university_id), "offering": str(offering_id) if offering_id else ""}
    return ok(
        request,
        {
            "items": await cached(
                request, "admission-conditions", params, lambda: repo(request).conditions(**params)
            )
        },
    )


@router.get("/admissions/major-scores")
async def major_scores(
    request: Request,
    offering_id: UUID,
    province_id: UUID,
    category: str = Query(min_length=1, max_length=100),
    batch: str = Query(min_length=1, max_length=100),
    year: int | None = Query(None, ge=1900, le=2100),
    cursor: str = Query("", max_length=64),
    limit: int = Query(50, ge=1, le=50),
    enrollment_type: str = Query("", max_length=100),
):
    return ok(
        request,
        await repo(request).major_scores(
            str(offering_id), str(province_id), category, batch, year, cursor, limit, enrollment_type
        ),
    )


@router.get("/fractional/coverage")
async def fractional_coverage(request: Request):
    return ok(
        request, {"items": await cached(request, "fractional-options", {}, repo(request).fractional_coverage)}
    )


@router.get("/fractional/tables/{table_id}")
async def fractional(
    request: Request,
    table_id: UUID,
    score: float | None = Query(None, ge=0, le=1000),
    offset: int = Query(0, ge=0, le=2000),
    limit: int = Query(50, ge=1, le=100),
):
    return ok(request, await repo(request).fractional(str(table_id), score, offset, limit))
