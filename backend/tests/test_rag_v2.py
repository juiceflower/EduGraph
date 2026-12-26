"""Phase3.1：实际派生库与明确Stub分别验证检索、预算和失败边界。"""

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.rag.context import bounded_context
from app.rag.contracts import Evidence, Route
from app.rag.optimized import PlanHint
from app.rag.plan import allocate, make_plan


def item(identifier, entity="a", text="真实事实"):
    return Evidence(
        evidence_id=identifier,
        entity_id=entity,
        entity_type="University",
        title=entity,
        text=text,
        source_record_id="source",
        field_path="intro",
        data_version="v",
    )


def test_balanced_budget_does_not_drop_second_entity():
    rows = [item(str(i), "a") for i in range(10)] + [item("b1", "b")]
    selected = allocate(rows, ["a", "b"], 5)
    assert len(selected) == 5 and {e.entity_id for e in selected} == {"a", "b"}


def test_context_balances_bytes_and_keeps_entities():
    selected, context = bounded_context(
        [item("a", "a", "中文事实。" * 500), item("b", "b", "另一事实。" * 500)]
    )
    assert len(context.encode()) <= 6000 and len(selected) == 2
    assert selected[0].text and selected[1].text


def test_plan_is_complete_and_query_type_controls_work():
    route = Route(kind="entity_lookup", entities=[{"entity_id": "a", "type": "University"}])
    fast = make_plan("在哪里", route)
    fixed = make_plan("在哪里", route, "fixed")
    assert fast.channels == ["structured"] and not fast.rerank and not fast.graph
    assert fixed.graph and fixed.rerank and fixed.channels != fast.channels
    assert make_plan("description", Route(kind="semantic_qa")).scope == "global"


def test_plan_hint_cannot_inject_cypher_or_unbounded_entities():
    with pytest.raises(ValidationError):
        PlanHint(intent="MATCH (n) RETURN n")
    with pytest.raises(ValidationError):
        PlanHint(intent="semantic_qa", cypher="MATCH (n)")
    with pytest.raises(ValidationError):
        PlanHint(intent="semantic_qa", entity_names=["a"] * 5)


async def test_real_entity_scope_uses_entity_index_candidates(resources):
    resources.rag.s = resources.rag.s.model_copy(update={"rag_cache_enabled": False})

    # 明确Stub只替代向量推理，仍查询真实Entity31数据；不用于任何效果实验。
    class VectorStub:
        async def embed(self, *args, **kwargs):
            return [[1.0] + [0.0] * 767]

        async def close(self):
            pass

    resources.rag.models = VectorStub()
    route = await resources.rag.route("请根据历史简介介绍北京大学的办学特色")
    evidence, trace = await resources.rag.retrieve("北京大学简介", route, mode="vector")
    assert evidence and all(e.entity_id == route.entities[0]["entity_id"] for e in evidence)
    assert "entity_exact_vector" in trace["channels"]


async def test_graph_restricts_relation_type_and_global_bounds(resources):
    resources.rag.s = resources.rag.s.model_copy(update={"rag_cache_enabled": False})
    route = await resources.rag.route("北京大学与哪些学科有图谱关系")
    evidence, trace = await resources.rag.retrieve("北京大学与哪些学科有图谱关系", route)
    assert evidence and all("HAS_DISCIPLINE" in e.text for e in evidence)
    assert trace["graph_nodes"] <= 100 and trace["graph_edges"] <= 150
    assert trace["graph_expansions"] == 1


async def test_filter_returns_three_requested_real_schools(resources):
    resources.rag.s = resources.rag.s.model_copy(update={"rag_cache_enabled": False})
    query = "浙江有哪些高校？按名称列出3所，只依据已导入目录。"
    route = await resources.rag.route(query)
    evidence, _ = await resources.rag.retrieve(query, route)
    assert route.kind == "entity_lookup" and len(evidence) == 3


async def test_alias_source_is_general_not_question_mapping(resources):
    route = await resources.rag.route("北大坐落在哪座城市？")
    assert route.kind == "entity_lookup" and route.entities[0]["name"] == "北京大学"


async def test_complete_school_name_is_protected_before_alias_expansion(resources):
    route = await resources.rag.route("西北大学在哪里？")
    assert route.entities[0]["name"] == "西北大学"


async def test_ambiguous_major_does_not_take_first(resources):
    route = await resources.rag.route("介绍一下计算机科学与技术专业")
    assert route.kind == "clarify" and len(route.entities) > 1


async def test_router_assist_failure_retains_rule_route(resources, monkeypatch):
    async def stub(query):
        return None

    monkeypatch.setattr(resources.rag, "_assist_plan", stub)
    resources.rag.s = resources.rag.s.model_copy(update={"rag_assist_router_enabled": True})
    assert (await resources.rag.route("我想了解科研与产业培养的关系脉络")).kind == "semantic_qa"


def test_multifact_score_does_not_count_one_school_twice():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval/phase31"))
    from common import evidence_score

    facts = [
        {"entity_id": uid, "expected_fact": text, "acceptable_evidence_ids": [eid]}
        for uid, text, eid in (("a", "事实甲", "a1"), ("b", "事实乙", "b1"))
    ]
    result = evidence_score({"required_facts": facts}, [item("a1", "a", "事实甲").model_dump()])
    assert result["multi_fact_recall"] == 0.5 and not result["all_facts"] and result["entity_coverage"] == 0.5


def test_context_truncation_is_not_counted_as_fact_support():
    from common import evidence_score

    q = {
        "required_facts": [{"entity_id": "a", "expected_fact": "末尾事实", "acceptable_evidence_ids": ["a1"]}]
    }
    assert evidence_score(q, [item("a1", "a", "截断的开头").model_dump()])["multi_fact_recall"] == 0


async def test_supplement_never_loops(resources, monkeypatch):
    resources.rag.s = resources.rag.s.model_copy(update={"rag_cache_enabled": False})
    calls = []

    async def no_candidates(query, route, plan, mode, scope, trace, user_scope):
        calls.append(plan.candidates)
        return []

    monkeypatch.setattr(resources.rag, "_text", no_candidates)
    route = Route(kind="semantic_qa", entities=[{"entity_id": "a", "name": "x", "type": "University"}])
    _, trace = await resources.rag.retrieve("没有证据", route)
    assert calls == [20, 40] and trace["supplement_count"] == 1
