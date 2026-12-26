"""选校口径、真实关系、精确分段与图引导召回的回归测试。"""

import json

import pytest

from app.rag.contracts import Evidence, Route
from app.rag.graph_ir import parse_graph_ir
from app.rag.grounding import missing_facet_queries


@pytest.mark.parametrize(
    ("question", "message"),
    [
        ("2023年北京本科理科600分一分一段对应什么位次？", "没有符合"),
        ("2023年北京本科综合600.123分一分一段对应什么位次？", "没有覆盖"),
        ("2023年北京本科600分一分一段对应什么位次？", "考生类别"),
    ],
)
async def test_fractional_does_not_substitute_table_or_band(resources, question, message):
    result = await resources.rag.query(question, "exact-fractional")
    assert message in result["answer"]
    assert not result["evidence"] and not result["citations"]


async def test_school_location_and_score_origin_are_distinct(resources):
    query = "有哪些211高校，学校所在地为江苏，生源地为安徽，2022年，考生类别为理科，院校最低分在500-700分？"
    result = await resources.rag.query(query, "school-score-scope")
    ir = result["retrieval_trace"]["filters"]["graph_ir"]
    assert ir["province_name"] == "江苏" and ir["score_province_name"] == "安徽"
    assert ir["score_scope"] == "school" and result["evidence"] and result["citations"]
    for item in result["evidence"]:
        match = json.loads(item["text"])
        score = match["historical_score"]
        assert match["province_name"] == "江苏"
        assert score["province_name"] == "安徽" and score["scope"] == "school"
        assert score["year"] == 2022 and score["category"] == "理科"
        assert 500 <= score["score"] <= 700 and score["source_record_id"]


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("2021年生源地为江西，湖南工业大学印刷工程专业最低分？", "江西"),
        ("2021年湖南工业大学印刷工程在江西的专业最低分？", "江西"),
        ("2021年湖南工业大学印刷工程专业最低分？", None),
    ],
)
def test_major_score_uses_admission_origin_outside_school_name(question, expected):
    entities = [
        {"type": "University", "name": "湖南工业大学", "entity_id": "university"},
        {"type": "MajorConcept", "name": "印刷工程", "entity_id": "major"},
        {"type": "Province", "name": "湖南", "entity_id": "hunan"},
        {"type": "Province", "name": "江西", "entity_id": "jiangxi"},
    ]
    result = parse_graph_ir(question, entities if "江西" in question else entities[:-1])
    assert result is not None and result.operation == "major_score_lookup"
    assert result.score_province_name == expected


async def test_major_threshold_is_tied_to_offering_record(resources):
    candidates = await resources.rag.repo._read(
        """MATCH (u:University {name:'南京航空航天大学'})-[:OFFERS]->(m:MajorOffering)
        WHERE m.name='国际经济与贸易'
        MATCH (m)-[:HAS_MAJOR_SCORE]->(s:MajorScoreRecord)-[:FOR_PROVINCE]->(p:Province)
        WHERE s.category IN ['理科','文科','物理类','历史类','综合'] AND s.score IS NOT NULL
        RETURN p.name AS province,s.year AS year,s.category AS category ORDER BY s.year DESC, s.record_id LIMIT 1""",
        {},
    )
    if not candidates:
        pytest.fail("验收所用开设实例缺少专业分来源")
    condition = candidates[0]
    query = (
        f"有哪些211高校，学校所在地为江苏，开设国际经济与贸易专业，生源地为{condition['province']}，"
        f"{condition['year']}年，考生类别为{condition['category']}，专业最低分在100-750分？"
    )
    result = await resources.rag.query(query, "major-score-scope")
    assert result["route"] == "graph_reasoning" and result["evidence"]
    for item in result["evidence"]:
        match = json.loads(item["text"])
        score = match["historical_score"]
        assert score["scope"] == "major"
        verified = await resources.rag.repo._read(
            """MATCH (u:University {entity_id:$uid})-[:OFFERS]->(m:MajorOffering {entity_id:$mid})
            -[:HAS_MAJOR_SCORE]->(s:MajorScoreRecord {record_id:$sid})
            RETURN m.name AS name,s.score AS score,s.source_record_id AS source""",
            {
                "uid": item["entity_id"],
                "mid": match["matched_offerings"][0]["entity_id"],
                "sid": score["record_id"],
            },
        )
        assert verified == [
            {"name": "国际经济与贸易", "score": score["score"], "source": score["source_record_id"]}
        ]


def test_facet_query_only_runs_for_missing_entity_facet():
    entities = [{"entity_id": "a", "type": "University", "name": "甲校"}]
    evidence = [
        Evidence(
            evidence_id="a",
            entity_id="a",
            entity_type="University",
            title="甲校",
            text="甲校坚持通识教育。",
            field_path="intro",
            source_record_id="source",
            data_version="v1",
        )
    ]
    slots = missing_facet_queries(
        "甲校办学特色与历史沿革", entities, ["profile", "history", "score"], evidence
    )
    assert [s["facet"] for s in slots] == ["history"]


async def test_local_ppr_fetches_second_hop(resources):
    route = await resources.rag.route("北京大学在哪里？")
    _, neighbors = await resources.rag.graph_engine.extract_subgraph_ppr(
        route.entities, "北京大学关联哪些学科"
    )
    assert neighbors and all("hop" in node for node in neighbors)


async def test_faceted_retrieval_runs_missing_subquery(resources, monkeypatch):
    # 固定检索响应只用于核对阶段调度与证据是否实际进入最终答案。
    produced_queries = []
    version = resources.settings.data_version
    school = {"entity_id": "u1", "name": "甲校", "type": "University"}

    async def search(query, *args, **kwargs):
        produced_queries.append(query)
        history = len(produced_queries) > 1
        return [
            Evidence(
                evidence_id="history" if history else "intro",
                entity_id=school["entity_id"],
                entity_type="University",
                title=school["name"],
                field_path="intro",
                text="甲校创办于1901年。" if history else "甲校侧重工程教育。",
                data_version=version,
                source_record_id="record",
            )
        ]

    monkeypatch.setattr(resources.rag, "_text", search)
    resources.rag.plan_overrides["ppr_subgraph"] = False
    route = Route(kind="semantic_qa", entities=[school])
    evidence, trace = await resources.rag.retrieve(
        "甲校办学特色与历史沿革", route, user_scope="facet-dispatch"
    )
    assert len(produced_queries) == 2
    assert trace["executed_subqueries"][0]["facet"] == "history"
    assert {item.evidence_id for item in evidence} == {"intro", "history"}


async def test_ppr_does_not_borrow_program_description_from_another_school(resources, monkeypatch):
    resource = resources.rag
    school = {"entity_id": "school", "name": "甲校", "type": "University"}
    concept = {"entity_id": "concept", "name": "软件工程", "type": "MajorConcept"}
    called_scopes = []

    async def neighborhood(*args):
        return (
            {
                "nodes": [{"id": "school"}],
                "edges": [{"type": "OFFERS", "source": "school", "target": "own"}],
                "stats": {"node_count": 1},
            },
            [{"entity_id": uid, "name": "软件工程", "type": "MajorOffering"} for uid in ("other", "own")],
        )

    async def search(query, route, plan, mode, scope, trace, user_scope):
        called_scopes.append(scope)
        entity_types = {"school": "University", "concept": "MajorConcept", "own": "MajorOffering"}
        return [
            Evidence(
                evidence_id=uid,
                entity_id=uid,
                entity_type=entity_types[uid],
                title=uid,
                text="软件工程培养方案",
                field_path="intro" if uid == "school" else "description",
                source_record_id=uid,
                data_version=resource.s.data_version,
            )
            for uid in scope
        ]

    monkeypatch.setattr(resource.graph_engine, "extract_subgraph_ppr", neighborhood)
    monkeypatch.setattr(resource, "_text", search)
    route = Route(kind="semantic_qa", entities=[school, concept])
    evidence, trace = await resource.retrieve(
        "甲校办学特色与软件工程专业培养内容", route, user_scope="ppr-own"
    )
    assert ["own"] in called_scopes and all("other" not in scope for scope in called_scopes)
    # 通用概念可以在回答里单独引用，只有本校实例能作为本校培养说明。
    assert {item.entity_id for item in evidence if item.entity_type == "MajorOffering"} == {"own"}
    assert "school" in {item.entity_id for item in evidence}
    assert trace["stages"]["ppr_selected"] == ["own"]
