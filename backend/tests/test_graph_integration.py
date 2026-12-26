import json

import pytest
from neo4j import READ_ACCESS, Query

from app.core.config import PROJECT_ROOT, get_settings
from app.data.normalize import canonical, entity_id, read_jsonl, score_rank
from app.repositories.graph import GraphRepository

pytestmark = pytest.mark.integration


async def test_all_universities_and_exact_import_counts(resources):
    manifest = json.loads(
        (PROJECT_ROOT / "data/manifests" / (get_settings().data_version + "-normalized.json")).read_text(
            encoding="utf8"
        )
    )
    async with resources.graph.session(
        database=get_settings().neo4j_database, default_access_mode=READ_ACCESS
    ) as session:
        result = await session.run(
            Query(
                "MATCH (u:University) RETURN count(u) AS n,count(DISTINCT u.entity_id) AS unique_ids",
                timeout=5,
            )
        )
        row = await result.single()
        assert row["n"] == row["unique_ids"] == manifest["entity_counts"]["University"] == 2889
        # 增量目录允许新增专业；原始版本的1599条仍需完整保留，而非约束整个数据库不能扩展。
        result = await session.run(
            "MATCH (n:MajorOffering) WHERE n.data_version=$version RETURN count(n) AS n",
            version=get_settings().data_version,
        )
        assert (await result.single())["n"] == manifest["entity_counts"]["MajorOffering"]


@pytest.mark.parametrize("sample_index", range(20))
async def test_20_core_entities_match_actual_readonly_source_export(resources, sample_index):
    version = get_settings().data_version
    sample = read_jsonl(PROJECT_ROOT / "data/raw" / version / "source_sample_20.jsonl")[sample_index]
    async with resources.graph.session(
        database=get_settings().neo4j_database, default_access_mode=READ_ACCESS
    ) as session:
        result = await session.run(
            Query(
                "MATCH (u:Entity {entity_id:$id}) RETURN u.name AS name,u.legacy_id AS legacy_id,u.raw_json AS raw,u.raw_sha256 AS sha",
                timeout=5,
            ),
            id=entity_id("university", sample["legacy_id"]),
        )
        row = await result.single()
        assert row["legacy_id"] == sample["properties"]["id"]
        assert row["name"] == sample["properties"]["name"]
        assert row["raw"] == canonical(sample["properties"])
        assert row["sha"] == sample["raw_sha256"]


async def test_structured_scores_exactly_match_same_source_conditions(resources):
    settings = get_settings()
    raw = read_jsonl(PROJECT_ROOT / "data/raw" / settings.data_version / "total_line.jsonl")
    chosen = next(r for r in raw if r["year"] == "2022" and score_rank(r["lowScore"])["score"] is not None)
    expected = [
        r
        for r in raw
        if all(r[k] == chosen[k] for k in ("fk_university_id", "fk_province_id", "year", "branch", "batch"))
    ]
    repo = GraphRepository(resources.graph, settings.neo4j_database)
    actual = await repo.scores(
        entity_id("university", chosen["fk_university_id"]),
        entity_id("province", chosen["fk_province_id"]),
        int(chosen["year"]),
        chosen["branch"],
        chosen["batch"],
        limit=50,
    )
    assert len(actual) == len(expected) > 0
    assert sorted((r["score"]["low_score_raw"], r["score"]["enrollment_type"]) for r in actual) == sorted(
        (r["lowScore"], r["enrollmentType"]) for r in expected
    )
    for row in actual:
        parsed = score_rank(row["score"]["low_score_raw"])
        assert row["score"].get("score") == parsed["score"]
        assert row["score"].get("rank") == parsed["rank"]


async def test_offerings_keep_distinct_identity_and_parameterized_name(resources):
    settings = get_settings()
    repo = GraphRepository(resources.graph, settings.neo4j_database)
    assert not await repo.university_by_name("北京大学' OR true //")
    universities = await repo.university_by_name("北京大学")
    assert universities[0]["university"]["legacy_id"] == 31
    offerings = await repo.offerings(universities[0]["university"]["entity_id"])
    assert offerings
    async with resources.graph.session(
        database=settings.neo4j_database, default_access_mode=READ_ACCESS
    ) as session:
        result = await session.run(
            "MATCH (m:MajorOffering)-[:INSTANCE_OF]->(c:MajorConcept) WITH c,count(m) AS n WHERE n>1 RETURN n LIMIT 1"
        )
        assert (await result.single())["n"] > 1
