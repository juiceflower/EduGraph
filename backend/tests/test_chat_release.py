"""问答上线回归：故障注入仅测试兜底，真实业务另用本机模型与浏览器验收。"""

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.rag import QueryInput
from app.providers.models import HTTPModelProvider
from app.rag.citations import restore_aliases
from app.rag.contracts import Evidence, Route, citation_ids
from app.rag.presentation import evidence_text


def test_grouped_citations_require_every_identifier_to_be_selected():
    aliases = {"E1": "stable-a", "E2": "stable-b"}
    assert (
        restore_aliases("事实 [E1, E2] 和 [E1、E2]", aliases)
        == "事实 [stable-a][stable-b] 和 [stable-a][stable-b]"
    )
    assert restore_aliases("伪造 [E1,E99]", aliases) == "伪造 [E1,E99]"
    with pytest.raises(ValueError):
        citation_ids(restore_aliases("伪造 [E1,E99]", aliases), set(aliases.values()))


async def test_campus_internet_question_is_not_mistaken_for_admission_prediction(resources):
    assert (await resources.rag.route("北京大学能上网吗？")).kind != "insufficient_evidence"


def test_structured_answer_is_readable_without_changing_evidence():
    source = {
        "text": '{"province_name":"北京","city_name":"北京海淀区","type":"University"}',
        "field_path": "properties",
        "source_kind": "structured",
    }
    assert evidence_text(source) == "省份：北京；城市：北京海淀区"
    assert "province_name" in source["text"]
    score = {
        "text": '{"year":2022,"score":null,"rank":1234,"low_score_raw":"--/1234"}',
        "field_path": "lowScore",
    }
    assert "最低分：未记录" in evidence_text(score, {"province_name": "浙江"})
    assert "生源地：浙江" in evidence_text(score, {"province_name": "浙江"})


def example():
    return Evidence(
        evidence_id="stable-source",
        entity_id="entity",
        entity_type="University",
        title="学校甲",
        text="历史资料中的学校甲。",
        source_record_id="source",
        field_path="intro",
        data_version="legacy-20261207-v1",
    )


def test_chat_context_is_uuid_not_arbitrary_query():
    assert QueryInput(query="它在哪里？", entity_id="11111111-1111-4111-8111-111111111111").entity_id
    with pytest.raises(ValidationError):
        QueryInput(query="它在哪里？", entity_id="MATCH (n) RETURN n")


@pytest.mark.parametrize("question", ["我580分能考上北京大学吗？", "查询北京一分一段表"])
async def test_new_product_boundaries_do_not_call_models(resources, question):
    result = await resources.rag.query(question, "boundary-unit")
    assert result["route"] == "insufficient_evidence" and result["usage"] == {} and not result["citations"]
    assert resources.rag.usage["calls"] == 0


async def test_outside_scope_is_clarified_without_generation(resources):
    result = await resources.rag.query("红烧肉怎么做？", "scope-unit")
    assert result["route"] == "clarify" and resources.rag.usage["calls"] == 0


async def test_context_id_selects_real_school(resources):
    school = (await resources.rag.repo.page("University", q="北京大学"))["items"][0]
    result = await resources.rag.query("它在哪里？\n实体标识：" + school["entity_id"], "context-unit")
    assert result["route"] == "entity_lookup" and result["citations"]
    assert all(e["entity_id"] == school["entity_id"] for e in result["evidence"])


async def test_real_missing_concept_provenance_is_explicitly_derived(resources):
    rows = await resources.rag.repo._read(
        "MATCH (c:Evidence31) WHERE c.source_record_id IS NULL RETURN c{.*,embedding:null} AS item LIMIT 1",
        {},
    )
    assert rows and rows[0]["item"]["entity_type"] == "MajorConcept"
    result = resources.rag.evidence(rows[0]["item"])
    assert result.source_kind == "derived_entity" and result.source_record_id.startswith("derived:")
    assert result.source_url is None
    assert (await resources.rag.repo.entity(result.entity_id))["type"] == "MajorConcept"


async def test_generation_timeout_returns_only_selected_evidence(resources, monkeypatch):
    from pydantic import SecretStr

    resources.rag.s = resources.rag.s.model_copy(update={
        "llm_base_url": "https://unit.invalid", "llm_model": "unit", "llm_api_key": SecretStr("unit-only"),
    })
    async def unavailable(*args, **kwargs):
        raise httpx.ReadTimeout("explicit failure stub")

    monkeypatch.setattr(HTTPModelProvider, "generate", unavailable)
    evidence = [example()]
    answer, usage = await resources.rag.generate("介绍学校甲", evidence)
    assert usage["generation_fallback"] == "provider_unavailable"
    assert "不是完整的综合回答" in answer and example().text in answer
    assert citation_ids(answer, {example().evidence_id}) == [example().evidence_id]
    assert resources.rag.usage["calls"] == 1


async def test_budget_does_not_trigger_hidden_generation_retry(resources):
    from pydantic import SecretStr

    resources.rag.s = resources.rag.s.model_copy(update={
        "llm_base_url": "https://unit.invalid", "llm_model": "unit", "llm_api_key": SecretStr("unit-only"),
    })
    resources.rag.usage["calls"] = resources.settings.rag_llm_call_budget
    with pytest.raises(HTTPException) as error:
        await resources.rag.generate("介绍学校甲", [example()])
    assert error.value.status_code == 429


async def test_generated_invalid_citation_is_not_shown(resources, monkeypatch):
    async def route(query):
        return Route(kind="semantic_qa")

    async def retrieve(*args, **kwargs):
        return [example()], {"degraded_reasons": [], "channels": ["unit-stub"]}

    async def generate(*args, **kwargs):
        return "伪造结论 [not-selected]", {}

    monkeypatch.setattr(resources.rag, "route", route)
    monkeypatch.setattr(resources.rag, "retrieve", retrieve)
    monkeypatch.setattr(resources.rag, "generate", generate)
    result = await resources.rag.query("介绍学校甲", "citation-unit")
    assert not result["citations"] and "伪造结论" not in result["answer"]
    assert "invalid_citation" in result["degraded_reasons"]


async def test_overlong_output_is_not_presented_as_complete(resources, monkeypatch):
    async def route(query):
        return Route(kind="semantic_qa")

    async def retrieve(*args, **kwargs):
        return [example()], {"degraded_reasons": [], "channels": ["unit-stub"]}

    async def generate(*args, **kwargs):
        return "未完成的结论 [stable-source]", {"finish_reason": "length"}

    monkeypatch.setattr(resources.rag, "route", route)
    monkeypatch.setattr(resources.rag, "retrieve", retrieve)
    monkeypatch.setattr(resources.rag, "generate", generate)
    result = await resources.rag.query("介绍学校甲", "length-unit")
    assert not result["citations"] and "未完成的结论" not in result["answer"]
    assert "output_token_budget_reached" in result["degraded_reasons"]
