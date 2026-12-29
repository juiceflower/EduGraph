"""Catalogue discovery tests use a built snapshot with explicit source and ownership fixtures."""

import asyncio
import json
import runpy
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.rag.catalog_discovery import plan_discovery
from app.rag.catalog_index import CatalogIndex, CatalogScope

ROOT = Path(__file__).resolve().parents[2]
SOURCE = "test-catalog-v8"
SHARED = "培养内容涵盖录音系统、音频采集、数字混音与声音编辑。学校目录对专业介绍均采用同一版公开说明，供学生查阅。"
ROBOT = (
    "青岚学院专业培养资料。核心内容涉及机器人控制与运动规划。"
    + "教学采用实验与工程训练相结合，教师指导学生完成阶段项目并记录实验观察。" * 8
    + "实践中学习视觉定位，以及工业设备的调试方法与安装规范。"
)


@pytest.fixture
def catalog(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "manifest.json").write_text(json.dumps({"data_version": SOURCE}), encoding="utf-8")
    parents = [("s1", "青岚学院", "河北"), ("s2", "云浦学院", "广东")]
    children = [
        ("m1", "s1", "录音艺术", SHARED), ("m2", "s2", "录音艺术", SHARED),
        ("m3", "s1", "机器人工程", ROBOT), ("m4", "s2", "不该入库的专业", ROBOT),
    ]
    entities = [
        {"entity_id": uid, "name": name, "province_name": province, "type": "University", "source_record_id": f"{SOURCE}:{uid}"}
        for uid, name, province in parents
    ] + [
        {"entity_id": uid, "university_id": school, "name": name, "description": text, "degree": "本科",
         "type": "MajorOffering", "source_record_id": f"{SOURCE}:{uid}"}
        for uid, school, name, text in children
    ]
    edges = [
        {"source": school if child != "m4" else "s1", "target": child, "kind": "OFFERS",
         "data_version": SOURCE, "provenance": "test-export"}
        for child, school, _, _ in children
    ]
    for file, items in [("entities.jsonl", entities), ("relationships.jsonl", edges)]:
        (source / file).write_text("\n".join(json.dumps(item, ensure_ascii=False) for item in items), encoding="utf-8")
    path = tmp_path / "catalog.sqlite3"
    build = runpy.run_path(str(ROOT / "scripts/build_content_index.py"))["build"]
    stats = build(source, path)
    assert stats["counts"]["shared_description"] == 2 and stats["counts"]["offerings"] == 3
    return CatalogIndex(path)


def test_context_snapshot_keeps_covering_relationship_and_deduplicates(catalog):
    hits = catalog.search("音频采集 数字混音", CatalogScope(province="河北", degree="本科"), 8)
    assert len(hits) == 1 and hits[0]["shared_schools"] == 2
    key = hits[0]["document_id"]
    assert {row["offering_id"] for row in catalog.bindings([key], CatalogScope())[key]} == {"m1", "m2"}
    assert [row["offering_id"] for row in catalog.bindings([key], CatalogScope(schools=("s1",)))[key]] == ["m1"]
    assert catalog.shared_offering_text("m1", "description", "录音艺术：" + SHARED[:37]) == 2
    assert catalog.search("任意内容", CatalogScope(schools=("不存在",)), 8) == []


async def test_unresolved_scope_and_unspecified_goal_require_clarification(catalog):
    for q in (
        "我想学数字混音，只考虑火星第一学院，有哪些专业？",
        "我想找专业，学习方向还没有想好。",
        "我想学数字混音，河北或广东的本科有哪些专业？",
    ):
        assert (await plan_discovery(q, catalog)).kind == "clarify"


async def test_learning_goal_resolution_has_no_neo4j_dependency(catalog, resources, monkeypatch):
    service = resources.rag
    service.catalog_index = catalog
    service.s = service.s.model_copy(update={"rag_cache_enabled": False, "rag_catalog_ranker": "lexical"})

    async def read(*args, **kwargs):
        pytest.fail("Catalogue discovery should use the source snapshot")

    monkeypatch.setattr(service.repo, "_read", read)
    question = "我想同时学机器人控制和视觉定位，只看河北本科，有哪些专业？"
    result = await service.query(question, "catalog-test", use_memory=False)
    assert result["route"] == "program_discovery" and result["citations"]
    assert {e["entity_id"] for e in result["evidence"]} == {"m3"}
    assert {e["source_scope"] for e in result["evidence"]} == {"school_attributed"}
    assert "机器人控制" in result["answer"] and "视觉定位" in result["answer"]
    with closing(sqlite3.connect(catalog.path)) as conn:
        for item in result["evidence"]:
            body, = conn.execute("SELECT body FROM document WHERE id=?", (item["document_id"],)).fetchone()
            assert item["text"] == body[item["source_start"]:item["source_end"]]
    trace = result["retrieval_trace"]
    assert trace["catalog_parents_examined"] > 0
    assert trace["hops"][1]["matched_offerings"] == 1


async def test_catalogue_answer_never_uses_shared_text_as_school_curriculum(catalog, resources):
    service = resources.rag
    service.catalog_index = catalog
    service.s = service.s.model_copy(update={"rag_cache_enabled": False, "rag_catalog_ranker": "lexical"})
    response = await service.query("我想学音频采集和数字混音，只看广东本科，有哪些专业？", "shared-test", use_memory=False)
    assert len(response["citations"]) == 1
    assert response["evidence"][0]["entity_id"] == "m2" and response["evidence"][0]["source_scope"] == "shared"
    assert "通用专业资料" in response["answer"]


async def test_cold_ranker_returns_lexical_results_without_waiting(catalog, resources, monkeypatch):
    service = resources.rag
    service.catalog_index = catalog
    service.s = service.s.model_copy(update={"rag_cache_enabled": False, "rag_catalog_ranker": "qwen"})
    warming = asyncio.Event()

    async def wait_for_weights():
        warming.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(service.catalog_ranker, "signature", lambda: (1, 1))
    monkeypatch.setattr(service.catalog_ranker, "warm", wait_for_weights)
    result = await service.query("我想学机器人控制，有哪些专业？", "cold-test", use_memory=False)
    await asyncio.wait_for(warming.wait(), 1)
    assert result["citations"] and "catalog_rank_qwen:timeout" not in result["degraded_reasons"]
    assert service._catalog_warmup_task and not service._catalog_warmup_task.done()
