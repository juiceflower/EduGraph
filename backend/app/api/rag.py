"""JSON 与 SSE 流式 GraphRAG 问答接口；复用既有认证、Origin 和 Lua 成本限流。"""

import json
from contextlib import aclosing
from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from neo4j.exceptions import DriverError, Neo4jError
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.dto import Envelope
from app.core.config import PROJECT_ROOT
from app.core.errors import DependencyUnavailable
from app.providers.models import provider_configs
from app.rag.contracts import RagAnswer
from app.rag.rewrite import HistoryTurn
from app.services.auth import current_user
from app.services.limiter import rate_policy

router = APIRouter(prefix="/api/v1/rag", tags=["rag"])


class QueryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=2, max_length=300)
    # 详情页传递公开实体标识，解决同名专业歧义；不接受任意Cypher或模型策略。
    entity_id: UUID | None = None
    conversation_id: UUID | None = None
    use_memory: bool = True
    # auto: 默认智能快路径+复杂跨界题自动升级 Agent；synthesis: 归纳生成+声明核验；agentic: 强制多步工具 Agent；extractive: 纯原文摘录。
    answer_mode: Literal["auto", "extractive", "synthesis", "agentic"] = "auto"
    # 旧客户端仍可提供 ID。服务器会从目录重新读取实体名称与类型。
    history: list[HistoryTurn] = Field(default_factory=list, max_length=4)

    @field_validator("query")
    @classmethod
    def nonblank(cls, value):
        value = value.strip()
        if len(value) < 2:
            raise ValueError("问题不能只包含空白")
        return value


def _sse_frame(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/query", dependencies=[Depends(rate_policy("ai"))], response_model=Envelope[RagAnswer])
async def query(body: QueryInput, request: Request, user=Depends(current_user)):
    question = body.query + (f"\n实体标识：{body.entity_id}" if body.entity_id else "")
    try:
        result = await request.app.state.resources.rag.query(
            question,
            user.id,
            history=body.history,
            conversation_id=body.conversation_id,
            use_memory=body.use_memory,
            answer_mode=body.answer_mode,
        )
    except httpx.TimeoutException as exc:
        raise HTTPException(504, "模型响应超时，请稍后手动重试") from exc
    except httpx.HTTPError as exc:
        # 不把上游响应正文、内部地址或鉴权头转发到浏览器。
        raise HTTPException(502, "模型服务暂时不可用，请稍后手动重试") from exc
    return {"code": "ok", "data": result, "request_id": request.state.request_id}


@router.post("/query/stream", dependencies=[Depends(rate_policy("ai"))])
async def query_stream(body: QueryInput, request: Request, user=Depends(current_user)):
    """SSE 按阶段推送进度、证据及完成核验的回答。"""
    question = body.query + (f"\n实体标识：{body.entity_id}" if body.entity_id else "")
    request_id = request.state.request_id
    rag = request.app.state.resources.rag

    async def event_generator():
        try:
            async with aclosing(rag.query_stream(
                question,
                user.id,
                body.history,
                conversation_id=body.conversation_id,
                use_memory=body.use_memory,
                answer_mode=body.answer_mode,
            )) as frames:
                async for item in frames:
                    yield _sse_frame(item["event"], item["data"])
        except HTTPException as exc:
            yield _sse_frame(
                "error",
                {"code": f"http_{exc.status_code}", "status": exc.status_code, "message": str(exc.detail), "request_id": request_id},
            )
        except httpx.TimeoutException:
            yield _sse_frame(
                "error",
                {"code": "http_504", "status": 504, "message": "模型响应超时，请稍后手动重试", "request_id": request_id},
            )
        except httpx.HTTPError:
            yield _sse_frame(
                "error",
                {"code": "http_502", "status": 502, "message": "模型服务暂时不可用，请稍后手动重试", "request_id": request_id},
            )
        except TimeoutError:
            yield _sse_frame(
                "error",
                {"code": "http_504", "status": 504, "message": "问答请求超时，请稍后重试", "request_id": request_id},
            )
        except (DriverError, Neo4jError, DependencyUnavailable):
            yield _sse_frame(
                "error",
                {"code": "http_503", "status": 503, "message": "知识库暂时不可用，请稍后重试", "request_id": request_id},
            )
        except (RuntimeError, ImportError, OSError):
            yield _sse_frame(
                "error",
                {"code": "http_503", "status": 503, "message": "本地模型服务暂时不可用", "request_id": request_id},
            )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-Request-ID": request_id,
        },
    )


@router.delete("/conversations/{conversation_id}/memory", status_code=204, dependencies=[Depends(rate_policy("public"))])
async def clear_memory(conversation_id: UUID, request: Request, user=Depends(current_user)):
    await request.app.state.resources.rag.memory.clear(user.id, conversation_id)
    return Response(status_code=204)


@router.get("/memory", dependencies=[Depends(rate_policy("public"))])
async def list_long_term_memory(request: Request, include_history: bool = False, user=Depends(current_user)):
    """透明查看当前登录用户的长期偏好记忆（支持查看双时态已失效演进记录）。"""
    items = await request.app.state.resources.rag.long_term_memory.list_facts(
        user.id, include_superseded=include_history
    )
    return {"code": "ok", "request_id": request.state.request_id, "data": {"items": items}}


@router.delete("/memory/{fact_id}", status_code=204, dependencies=[Depends(rate_policy("public"))])
async def delete_long_term_memory(fact_id: int, request: Request, user=Depends(current_user)):
    await request.app.state.resources.rag.long_term_memory.delete_fact(user.id, fact_id)
    return Response(status_code=204)


@router.delete("/memory", status_code=204, dependencies=[Depends(rate_policy("public"))])
async def clear_long_term_memory(request: Request, user=Depends(current_user)):
    await request.app.state.resources.rag.long_term_memory.clear_all(user.id)
    return Response(status_code=204)


@router.get("/status", dependencies=[Depends(rate_policy("public", fail_closed=False))])
async def status(request: Request):
    """轻量能力说明：不加载GPU、不触发模型推理，不把凭据或服务地址暴露到前端。"""
    r = request.app.state.resources
    try:
        indexes = await r.rag.repo._read(
            "SHOW INDEXES YIELD name,state WHERE name IN ['evidence31_fulltext','evidence31_vector'] RETURN name,state",
            {},
        )
        graph_available = True
    except (DriverError, Neo4jError, TimeoutError):
        indexes, graph_available = [], False
    corpus = PROJECT_ROOT / "data/manifests/phase31-corpus.json"
    model_manifest = PROJECT_ROOT / "data/manifests/phase3-models.json"
    models = json.loads(model_manifest.read_text(encoding="utf8")) if model_manifest.exists() else {}
    local_ready = all(
        (
            r.settings.rag_model_cache
            / ("models--" + name.replace("/", "--"))
            / "snapshots"
            / models.get(kind, {}).get("revision", "missing")
        ).is_dir()
        for kind, name in [("embedding", "BAAI/bge-base-zh-v1.5"), ("reranker", "BAAI/bge-reranker-base")]
    )
    ready = len(indexes) == 2 and all(i["state"] == "ONLINE" for i in indexes)
    return {
        "code": "ok",
        "request_id": request.state.request_id,
        "data": {
            "structured_available": graph_available,
            "semantic_configured": provider_configs(r.settings)[0].configured,
            "indexes_ready": ready,
            "local_models_present": local_ready,
            "evidence_count": json.loads(corpus.read_text(encoding="utf8")).get("chunk_count", 0)
            if corpus.exists()
            else 0,
            "max_question_length": 300,
            "context_mode": "scoped_conversation_focus",
            "memory_ttl_seconds": r.settings.rag_memory_ttl,
            "catalog_index_ready": r.settings.rag_catalog_enabled and bool(r.rag.catalog_index.revision()),
            "catalog_vectors_ready": r.settings.rag_catalog_vector_enabled
            and r.rag.catalog_vectors.available_for(r.rag.catalog_index.revision()),
            "agentic_enabled": r.settings.rag_agentic_enabled and provider_configs(r.settings)[0].configured,
            "features": [
                "multi_hop_graph_ir",
                "text_to_entity_grounding",
                "ppr_subgraph",
                "fractional_linkage",
                "sse_stream",
                "retrieval_channel_failover",
                "verified_source_spans",
                "session_entity_memory",
                "agentic_tool_orchestrator",
                "catalog_hybrid_vector",
                "claim_level_nli_verifier",
                "tiered_l0_l1_l2_context",
                "bitemporal_user_memory",
            ],
            "notice": "历史资料 GraphRAG 问答；支持多跳条件筛选、跨校图谱对比、曾用名反查、一分一段历史位次联动与子图可视化，不做录取概率预测。",
        },
    }
