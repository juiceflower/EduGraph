from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(tags=["health"])


@router.get("/health/live")
async def live(request: Request):
    return {"code": "ok", "data": {"status": "alive", "phase": "3.1"}, "request_id": request.state.request_id}


@router.get("/health/ready")
async def ready(request: Request):
    checks = await request.app.state.resources.readiness()
    up = all(item["status"] == "up" for item in checks.values())
    return JSONResponse(
        status_code=200 if up else 503,
        content={
            "code": "ok" if up else "dependency_unavailable",
            "data": {
                "status": "ready" if up else "not_ready",
                "dependencies": checks,
                "data_version": request.app.state.settings.data_version,
            },
            "request_id": request.state.request_id,
        },
    )
