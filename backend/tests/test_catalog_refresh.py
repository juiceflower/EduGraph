"""目录更新的真实查询回归：简称、专业覆盖、空白规范化和院校作用域。"""

import pytest

from app.repositories.catalog import CatalogRepository


@pytest.mark.parametrize("query", ["临床医学", "汉语言文学", "计算机"])
async def test_extended_major_catalog_is_searchable(resources, query):
    repo = CatalogRepository(resources.graph, resources.settings.neo4j_database)
    result = await repo.page("MajorConcept", q=query)
    assert result["total_count"] > 0 and result["items"]


async def test_school_alias_does_not_match_unrelated_name(resources):
    result = await resources.rag.repo.page("University", q="  北大  ")
    assert result["items"] and all("北京大学" in row["name"] for row in result["items"])
    assert not any(row["name"] == "西北大学" for row in result["items"])


async def test_school_scoped_major_pagination(resources):
    school = (await resources.rag.repo.page("University", q="北京大学"))["items"][0]
    first = await resources.rag.repo.page("MajorOffering", university_id=school["entity_id"], limit=3)
    assert first["items"] and first["total_count"] >= len(first["items"])
    if first["next_cursor"]:
        second = await resources.rag.repo.page(
            "MajorOffering", university_id=school["entity_id"], limit=3, cursor=first["next_cursor"]
        )
        assert {i["entity_id"] for i in first["items"]}.isdisjoint(i["entity_id"] for i in second["items"])
        assert second["total_count"] == first["total_count"]
