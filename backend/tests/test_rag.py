"""算法单元测试使用明确 Stub tokenizer；真实业务测试仍访问实际 Neo4j/Redis。"""

import httpx
import pytest

from app.main import app
from app.rag.contracts import citation_ids, rrf, stable_chunk_id, token_chunks


class StubTokenizer:
    # 每字符一 token，只验证预算和稳定性，不作为任何真实模型效果数据。
    def encode(self, text, add_special_tokens=True):
        return [ord(x) for x in text]

    def decode(self, tokens, skip_special_tokens=True):
        return "".join(chr(x) for x in tokens)


def test_rrf_rank_fusion_deduplicates():
    assert rrf([["a", "a", "b"], ["b", "c"]]) == ["b", "a", "c"]


def test_chunk_stability_and_budget():
    tokenizer = StubTokenizer()
    chunks = token_chunks(tokenizer, "高校简介。" * 300, prefix="北京大学：")
    assert chunks and max(len(tokenizer.encode(c)) for c in chunks) <= 480
    assert len(chunks) == len(set(chunks))
    key = stable_chunk_id("a", "intro", 0, chunks[0], "v1")
    assert key == stable_chunk_id("a", "intro", 0, chunks[0], "v1")
    assert key != stable_chunk_id("a", "intro", 0, chunks[0], "v2")


def test_invalid_citation_is_rejected():
    assert citation_ids("事实 [a]", {"a"}) == ["a"]
    with pytest.raises(ValueError):
        citation_ids("伪造 [b]", {"a"})
    with pytest.raises(ValueError):
        citation_ids("未闭合 [a", {"a"})


def test_blank_rag_input_is_invalid():
    from pydantic import ValidationError

    from app.api.rag import QueryInput

    with pytest.raises(ValidationError):
        QueryInput(query="   ")


@pytest.mark.parametrize(
    "query,expected",
    [
        ("北京大学在哪里", "entity_lookup"),
        ("今年北京大学录取概率", "insufficient_evidence"),
        ("北京大学分数是多少", "clarify"),
        ("北京大学开设哪些专业", "graph_relation"),
    ],
)
async def test_real_router_rules(resources, query, expected):
    assert (await resources.rag.route(query)).kind == expected


async def test_rag_api_requires_session_and_rejects_bad_input():
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1",
            headers={"Origin": "http://127.0.0.1:5173"},
        ) as client:
            assert (
                await client.post("/api/v1/rag/query", json={"query": "北京大学在哪里"})
            ).status_code == 401


async def test_real_structured_rag_has_evidence_without_models(resources):
    result = await resources.rag.query("北京大学在哪里", 1)
    assert result["route"] == "entity_lookup"
    assert result["evidence"] and result["citations"]
    assert result["usage"] == {} and resources.rag.models.encoder is None


async def test_score_school_province_and_batch_substring_regression(resources):
    route = await resources.rag.route(
        "2018年北京工业大学在贵州理科国家专项计划本科批普通类的最低录取分数是多少？"
    )
    assert route.kind == "score_lookup"
    assert route.filters["province_name"] == "贵州" and route.filters["enrollment_type"] == "普通类"


async def test_embedding_failure_keeps_real_fulltext_and_releases_user(resources):
    class FailingModelsStub:
        async def embed(self, *args, **kwargs):
            raise RuntimeError("explicit unit stub")

        async def close(self):
            pass

    resources.rag.s = resources.rag.s.model_copy(update={"rag_cache_enabled": False, "llm_base_url": ""})
    resources.rag.models = FailingModelsStub()
    result = await resources.rag.query("介绍北京大学的办学特色", 1)
    assert result["citations"] and "fulltext" in result["retrieval_trace"]["channels"]
    assert "vector:error" in result["degraded_reasons"] and not resources.rag.active_users


@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ReadTimeout])
async def test_llm_transport_retry_bound_is_explicit_stub(failure):
    from app.providers.models import HTTPModelProvider, ProviderConfig

    attempts = 0

    async def transport_stub(request):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise failure("explicit transport stub", request=request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "unit reply"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport_stub)) as client:
        provider = HTTPModelProvider(
            ProviderConfig("llm", "https://unit.invalid", "unit-model", "unit-stub-key", 1), client
        )
        if failure is httpx.ConnectError:
            result = await provider.generate([{"role": "user", "content": "unit"}], 64)
            assert result["choices"] and attempts == 2
        else:
            with pytest.raises(httpx.ReadTimeout):
                await provider.generate([{"role": "user", "content": "unit"}], 64)
            assert attempts == 1


def test_assisted_route_schema_cannot_create_cypher():
    from pydantic import ValidationError

    from app.rag.service import RouteHint

    assert RouteHint.model_validate({"kind": "semantic_qa", "cypher": "ignored"}).model_dump() == {
        "kind": "semantic_qa"
    }
    with pytest.raises(ValidationError):
        RouteHint.model_validate({"kind": "MATCH (n) RETURN n"})


async def test_rag_cache_real_user_and_corpus_version_isolation(resources):
    from app.rag.contracts import Route

    school = (await resources.rag.repo.page("University", limit=1))["items"][0]
    route = Route(kind="entity_lookup", entities=[school])
    first, _ = await resources.rag.retrieve("address", route, user_scope="unit-a")
    before = resources.metrics.counters["neo4j.queries"]
    second, trace = await resources.rag.retrieve("address", route, user_scope="unit-a")
    assert first == second and trace["served_from_cache"]
    assert resources.metrics.counters["neo4j.queries"] == before
    await resources.rag.retrieve("address", route, user_scope="unit-b")
    assert resources.metrics.counters["neo4j.queries"] > before
    before = resources.metrics.counters["neo4j.queries"]
    # 显式版本 Stub，不修改真实知识清单；Redis 和 Neo4j 查询本身保持真实。
    resources.rag._corpus_version = lambda: "unit-next-corpus"
    await resources.rag.retrieve("address", route, user_scope="unit-a")
    assert resources.metrics.counters["neo4j.queries"] > before
