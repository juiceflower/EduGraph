import logging
import re
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from neo4j.exceptions import Neo4jError, ServiceUnavailable
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from app.api.business import router as business_router
from app.api.exploration import router as exploration_router
from app.api.health import router as health_router
from app.api.operations import router as operations_router
from app.api.rag import router as rag_router
from app.core.config import get_settings
from app.core.errors import DependencyUnavailable
from app.core.logging import configure_logging
from app.core.metrics import request_id_context
from app.db.resources import Resources

logger = logging.getLogger("edugraph")


@asynccontextmanager
async def lifespan(app: FastAPI):
    import asyncio
    import os

    configure_logging()
    app.state.settings = get_settings()
    app.state.resources = Resources(app.state.settings)
    warmup_task = None
    # 生产/开发服务器启动后在后台静默预热本地 Embedding 模型，消除首次语义问答 30+ 秒冷启动等待；
    # 单元测试环境（PYTEST_CURRENT_TEST）不触发预热，保持零 GPU 开销。
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        async def _warmup():
            try:
                await app.state.resources.rag.models.load_encoder()
                logger.info("rag_encoder_preloaded")
            except Exception as exc:
                logger.warning("rag_encoder_preload_skipped", extra={"error_type": type(exc).__name__})
            rev = app.state.resources.rag.catalog_index.revision()
            if rev:
                if app.state.resources.rag.catalog_vectors.available_for(rev):
                    await asyncio.to_thread(app.state.resources.rag.catalog_vectors._ensure_loaded, rev)
                    logger.info("catalog_vectors_preloaded")
                app.state.resources.rag.warm_catalog_in_background()

        warmup_task = asyncio.create_task(_warmup())
    logger.info("application_started")
    try:
        yield
    finally:
        if warmup_task and not warmup_task.done():
            warmup_task.cancel()
        await app.state.resources.close()
        logger.info("application_stopped")


app = FastAPI(
    title="EduGraph",
    version="0.4.1",
    lifespan=lifespan,
    description="高校历史目录、专业、关系、录取分数、个人收藏历史与证据驱动的 GraphRAG 问答；不提供录取预测。",
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    supplied = request.headers.get("X-Request-ID", "")
    request.state.request_id = (
        supplied if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", supplied) else uuid.uuid4().hex
    )
    request_id_context.set(request.state.request_id)
    started = time.perf_counter()
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        allowed = {value.strip() for value in request.app.state.settings.allowed_origins.split(",")}
        if request.headers.get("origin") not in allowed:
            response = JSONResponse(
                status_code=403,
                content={
                    "code": "origin_rejected",
                    "message": "请求来源校验失败",
                    "request_id": request.state.request_id,
                },
            )
            response.headers["X-Request-ID"] = request.state.request_id
            logger.info("origin_rejected", extra={"request_id": request.state.request_id, "status": 403})
            return response
    try:
        response = await call_next(request)
    except Exception as exc:
        logger.error(
            "request_failed", extra={"request_id": request.state.request_id, "error_type": type(exc).__name__}
        )
        unavailable = isinstance(exc, (SQLAlchemyError, Neo4jError, ServiceUnavailable))
        response = JSONResponse(
            status_code=503 if unavailable else 504 if isinstance(exc, TimeoutError) else 500,
            content={
                "code": "dependency_unavailable"
                if unavailable
                else "request_timeout"
                if isinstance(exc, TimeoutError)
                else "internal_error",
                "message": "服务暂时不可用"
                if unavailable
                else "请求超时"
                if isinstance(exc, TimeoutError)
                else "Internal server error",
                "request_id": request.state.request_id,
            },
        )
    response.headers["X-Request-ID"] = request.state.request_id
    logger.info(
        "request_completed",
        extra={
            "request_id": request.state.request_id,
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
        },
    )
    return response


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        headers=exc.headers,
        content={
            "code": f"http_{exc.status_code}",
            "message": str(exc.detail),
            "request_id": request.state.request_id,
        },
    )


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    # Do not echo request input: later payloads may contain passwords or prompts.
    return JSONResponse(
        status_code=422,
        content={
            "code": "validation_error",
            "message": "Invalid request",
            "details": [{"loc": list(e["loc"]), "type": e["type"]} for e in exc.errors()],
            "request_id": request.state.request_id,
        },
    )


@app.exception_handler(DependencyUnavailable)
async def dependency_error(request: Request, exc: DependencyUnavailable):
    return JSONResponse(
        status_code=503,
        content={
            "code": "dependency_unavailable",
            "message": str(exc),
            "request_id": request.state.request_id,
        },
    )


app.include_router(health_router)
app.include_router(business_router)
app.include_router(exploration_router)
app.include_router(rag_router)
app.include_router(operations_router)
app.include_router(health_router, prefix="/api/v1", include_in_schema=False)
