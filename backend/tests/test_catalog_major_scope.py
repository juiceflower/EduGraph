"""专业详情的关联高校应分页检索，不能仅返回固定前50条。"""


async def test_major_scoped_universities_are_real_relationships(resources):
    repo = resources.rag.repo
    major = (await repo.page("MajorConcept", q="软件工程"))["items"][0]
    result = await repo.page("University", major_id=major["entity_id"], limit=3)
    assert result["items"] and result["total_count"] >= len(result["items"])
    for school in result["items"]:
        edges = await repo._read(
            "MATCH (u:University {entity_id:$uid})-[:OFFERS]->(o:MajorOffering)-[:INSTANCE_OF]->(m:MajorConcept {entity_id:$mid}) RETURN count(o) AS n",
            {"uid": school["entity_id"], "mid": major["entity_id"]},
        )
        assert edges[0]["n"] > 0
