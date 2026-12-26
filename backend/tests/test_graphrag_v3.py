"""GraphRAG 2.0 单元与真实图谱集成测试（不触发外部付费 LLM 调用）。"""

import json

import httpx
import pytest
from pydantic import ValidationError

from app.main import app
from app.rag.aliases import expand_university_aliases, extract_honors
from app.rag.contracts import Evidence
from app.rag.graph_ir import GraphQueryIR, compute_ppr
from app.rag.grounding import allocate_faceted, detect_facets, verify_grounding
from app.rag.rewrite import EntityRef, HistoryTurn, rewrite_with_history


def _ev(eid, entity_id, text, field_path="intro", source_kind="text", title="高校"):
    return Evidence(
        evidence_id=eid,
        entity_id=entity_id,
        entity_type="University",
        title=title,
        text=text,
        source_record_id="src-" + eid,
        field_path=field_path,
        data_version="legacy-20261207-v1",
        source_kind=source_kind,
    )


def test_alias_expansion_protects_full_names_and_non_school_phrases():
    expanded, applied = expand_university_aliases("西北大学和北大、复旦的区别，具有重大意义", ["西北大学"])
    assert "西北大学" in expanded
    assert "北京大学" in expanded and "复旦大学" in expanded
    assert "重大意义" in expanded and "重庆大学意义" not in expanded
    assert len(applied) == 2


def test_honor_extraction_ignores_batch_names():
    assert extract_honors("江苏2022年本科批物理类211和双一流高校") == ["211工程", "双一流"]
    assert "普通本科" not in extract_honors("2022年本科一批录取分数")


def test_graph_query_ir_forbids_arbitrary_cypher():
    with pytest.raises(ValidationError):
        GraphQueryIR(operation="MATCH (n) RETURN n")
    with pytest.raises(ValidationError):
        GraphQueryIR(operation="multi_hop_filter", cypher="MATCH (n) DELETE n")


def test_ppr_ranks_direct_high_weight_neighbors_higher():
    adj = {
        "u1": [("d1", 2.0), ("d2", 0.5)],
        "d1": [("u1", 1.4), ("u2", 1.0)],
        "d2": [("u1", 0.35)],
        "u2": [("d1", 0.7)],
    }
    scores = compute_ppr(adj, {"u1": 1.0})
    assert scores["u1"] > scores["d1"] > scores["d2"]
    assert scores["d1"] > scores["u2"] > 0


def test_faceted_allocation_keeps_every_entity_and_facet():
    pool = [
        _ev("cmp", "a", "共同学科", field_path="graph_set_compare", source_kind="graph"),
        _ev("a_loc", "a", '{"province_name":"北京"}', field_path="properties", source_kind="structured"),
        _ev("a_prof1", "a", "学校甲办学侧重", field_path="intro"),
        _ev("a_prof2", "a", "学校甲科研补充", field_path="intro"),
        _ev("b_loc", "b", '{"province_name":"山西"}', field_path="properties", source_kind="structured"),
        _ev("b_prof", "b", "学校乙办学侧重", field_path="intro"),
    ]
    facets = detect_facets("比较两校的地域和办学侧重")
    selected = allocate_faceted(pool, ["a", "b"], facets, budget=6)
    ids = {e.evidence_id for e in selected}
    assert {"cmp", "a_loc", "b_loc", "a_prof1", "b_prof"}.issubset(ids)


def test_claim_grounding_flags_unsupported_numbers():
    ev = [_ev("e1", "u1", "北京大学位于北京市海淀区，创办于1898年。")]
    good = verify_grounding("北京大学位于北京市海淀区，创办于1898年。[e1]", ev)
    assert good["checked_claims"] == 1 and good["support_ratio"] == 1.0 and not good["flagged_claims"]
    bad = verify_grounding("北京大学创办于2055年，最低分748分。[e1]", ev)
    assert bad["support_ratio"] == 0.0 and "2055" in bad["flagged_claims"][0]["missing_numbers"]


def test_multi_turn_coreference_rewrite():
    history = [
        HistoryTurn(
            query="北京大学在哪里？",
            entities=[EntityRef(entity_id="u-pku", name="北京大学", type="University")],
        )
    ]
    rewritten, inherited, changed = rewrite_with_history("它和复旦大学对比一下学科", history)
    assert changed and "北京大学" in rewritten and "复旦大学" in rewritten
    assert inherited[0]["entity_id"] == "u-pku"

    history2 = [
        HistoryTurn(
            query="比较北京和清华",
            entities=[
                EntityRef(entity_id="u-pku", name="北京大学", type="University"),
                EntityRef(entity_id="u-thu", name="清华大学", type="University"),
            ],
        )
    ]
    rewritten2, _, changed2 = rewrite_with_history("这两所学校有哪些共同学科？", history2)
    assert changed2 and "北京大学" in rewritten2 and "清华大学" in rewritten2


async def test_fixed_location_keywords_route_to_entity_lookup(resources):
    route = await resources.rag.route("红河职业技术学院具体在哪个城市？只看已有资料。")
    assert route.kind == "entity_lookup" and route.entities[0]["name"] == "红河职业技术学院"


async def test_two_stage_text_to_entity_grounding_resolves_former_name(resources):
    # 留出集原失败题 holdout-054：前身叫江西冶金学院 -> 江西理工大学
    route = await resources.rag.route("不记得现在的校名了：前身叫江西冶金学院的学校，历史资料能说明什么办学定位？")
    assert route.kind == "semantic_qa"
    assert route.entities and route.entities[0]["name"] == "江西理工大学"
    assert route.entities[0].get("grounded_via") == "text_to_entity_hop"
    assert route.filters.get("bridge_chunk_ids")

    # 虚构校名不可误命中，必须安全回到 clarify
    fake = await resources.rag.route("火星第一大学具体在哪个城市？")
    assert fake.kind == "clarify" and not fake.entities


async def test_real_multi_hop_filter_graph_reasoning(resources):
    resources.rag.s = resources.rag.s.model_copy(update={"rag_cache_enabled": False})
    result = await resources.rag.query("江苏省有哪些211高校开设国际经济与贸易专业？", "mhop-unit")
    assert result["route"] == "graph_reasoning"
    assert result["evidence"] and result["citations"]
    assert result["usage"] == {}
    # 必须严格命中江苏省内 211 高校，绝不能因同名专业实例截断而漏掉省份条件
    for ev in result["evidence"]:
        payload = json.loads(ev["text"])
        assert payload["province_name"] == "江苏"
        assert "211工程" in payload["honor_tags"]
    sg = result["retrieval_trace"]["subgraph"]
    assert sg["stats"]["node_count"] > 0 and sg["stats"]["edge_count"] > 0
    assert "multi_hop_filter" in result["retrieval_trace"]["channels"]


async def test_real_set_compare_graph_reasoning(resources):
    resources.rag.s = resources.rag.s.model_copy(update={"rag_cache_enabled": False})
    result = await resources.rag.query("对比北京大学和清华大学的共同学科与差异专业", "cmp-unit")
    assert result["route"] == "graph_reasoning"
    assert result["evidence"] and result["citations"]
    payload = json.loads(result["evidence"][0]["text"])
    assert payload["common_discipline_count"] > 0
    sg = result["retrieval_trace"]["subgraph"]
    assert any(n["role"] == "shared" for n in sg["nodes"])


async def test_real_aggregate_community_summary(resources):
    resources.rag.s = resources.rag.s.model_copy(update={"rag_cache_enabled": False})
    result = await resources.rag.query("统计江苏省高校的层次与学科分布概况", "agg-unit")
    assert result["route"] == "graph_reasoning"
    assert result["evidence"] and result["citations"]
    payload = json.loads(result["evidence"][0]["text"])
    assert payload["total_universities"] > 50
    assert result["retrieval_trace"]["subgraph"]["stats"]["node_count"] > 1


async def test_real_fractional_table_and_rank_linkage(resources):
    resources.rag.s = resources.rag.s.model_copy(update={"rag_cache_enabled": False})
    result = await resources.rag.query("2023年北京本科综合600分一分一段对应什么历史位次和同位次高校？", "frac-unit")
    assert result["route"] == "fractional_lookup"
    assert result["evidence"] and result["citations"]
    assert result["usage"] == {}
    first = json.loads(result["evidence"][0]["text"])
    assert first["year"] == 2023 and first["cumulative_rank"] is not None
    assert "历史" in result["answer"]
    assert result["retrieval_trace"]["subgraph"]["stats"]["node_count"] >= 2


async def test_real_ppr_subgraph_on_entity_lookup(resources):
    resources.rag.s = resources.rag.s.model_copy(update={"rag_cache_enabled": False})
    result = await resources.rag.query("北京大学在哪里？", "ppr-unit")
    assert result["route"] == "entity_lookup"
    sg = result["retrieval_trace"]["subgraph"]
    assert sg["stats"]["ppr_applied"] is True
    assert sg["stats"]["node_count"] >= 3 and sg["stats"]["edge_count"] >= 2


async def test_sse_stream_endpoint_auth_and_events(resources):
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1",
            headers={"Origin": "http://127.0.0.1:5173"},
        ) as client:
            resp = await client.post("/api/v1/rag/query/stream", json={"query": "北京大学在哪里"})
            assert resp.status_code == 401

    # 直接测试流式生成器完整事件序列（不调用外部 LLM）
    events = []
    async for ev in resources.rag.query_stream("对比北京大学与清华大学的共同学科", "stream-unit"):
        events.append(ev)
    names = [e["event"] for e in events]
    assert "stage" in names and "trace" in names and "delta" in names and names[-1] == "done"
    trace_ev = next(e for e in events if e["event"] == "trace")
    assert trace_ev["data"]["subgraph"]["stats"]["node_count"] > 0
    done_ev = events[-1]["data"]
    assert done_ev["citations"] and done_ev["retrieval_trace"]["grounding"]["checked_claims"] >= 1
    assert "stream-unit" not in resources.rag.active_users
