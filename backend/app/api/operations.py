"""运维只读接口：只允许本机直连读取聚合指标，没有公网重置或配置开关。"""

import ipaddress

from fastapi import APIRouter, HTTPException, Request

router = APIRouter()


@router.get("/internal/metrics", include_in_schema=False)
async def metrics(request: Request):
    # 同时检查 TCP 对端和 Host；不信任客户端 X-Forwarded-For，也拒绝外部域名的重绑定访问。
    try:
        local = request.client is not None and ipaddress.ip_address(request.client.host).is_loopback
    except ValueError:
        local = False
    if not local or request.url.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise HTTPException(403, "指标仅允许本机访问")
    resources = request.app.state.resources
    return {
        "rag": {
            "cache": resources.rag.cache.metrics.snapshot(),
            "model_calls": dict(resources.rag.models.calls),
            "llm_usage": dict(resources.rag.usage),
        },
        "data_version": resources.settings.data_version,
        "configuration": {
            "cache_enabled": resources.settings.cache_enabled,
            "mutex_enabled": resources.settings.cache_mutex_enabled,
            "rate_limit_enabled": resources.settings.rate_limit_enabled,
            "origin_concurrency": resources.settings.origin_concurrency,
            "redis_pool_size": resources.settings.redis_pool_size,
            "worker_scope": "single_process",
        },
        **resources.metrics.snapshot(),
    }
