import pytest

from app.rag.school_program import program_request


@pytest.mark.parametrize(
    ("question", "name", "selection"),
    [
        ("南京航空航天大学的办学特色和自动化（航空电子与控制）专业会学什么？", "自动化(航空电子与控制)", "named"),
        ("电子信息工程这个专业主要学什么，再说南京航空航天大学的办学侧重。", "电子信息工程", "named"),
        ("请介绍南京航空航天大学的院校概况，再任选一个开设专业讲讲培养说明。", None, "example"),
        ("先说南京航空航天大学的校情，再介绍该专业的培养目标。", None, "unresolved"),
    ],
)
def test_program_request_separates_school_and_major(question, name, selection):
    school = {"name": "南京航空航天大学"}
    request = program_request(question, school, [])
    assert request["name"] == name
    assert request["selection"] == selection
    assert program_request("南京航空航天大学有哪些本科专业？", school, []) is None


async def test_compound_answer_preserves_both_sources_in_json_and_stream(resources, monkeypatch):
    async def unexpected_model(*args, **kwargs):
        raise AssertionError("可核对的资料摘录无需生成模型")

    service = resources.rag
    monkeypatch.setattr(service, "generate", unexpected_model)
    question = "能讲讲南京航空航天大学的校情吗，再看看飞行器控制与信息工程专业怎么培养。"
    json_result = await service.query(question, "school-program-json")
    frames = [frame async for frame in service.query_stream(question, "school-program-sse")]
    trace = next(frame["data"] for frame in frames if frame["event"] == "trace")
    sse_result = frames[-1]["data"]
    assert frames[-1]["event"] == "done"
    assert sse_result["answer"] == json_result["answer"]
    assert sse_result["citations"] == json_result["citations"]
    assert "学校特色" in sse_result["answer"]
    school, offering = sse_result["evidence"]
    assert (school["title"], school["field_path"]) == ("南京航空航天大学", "intro")
    assert (offering["title"], offering["field_path"]) == ("飞行器控制与信息工程", "description")
    assert offering["evidence_id"].startswith("catalog-")
    if service.s.rag_catalog_enabled and service.catalog_index.revision():
        assert offering["source_scope"] == "shared"
        assert sse_result["retrieval_trace"]["school_program"]["program_shared_schools"] > 1
        assert "通用专业资料" in sse_result["answer"]
    else:
        assert "本校专业培养内容" in sse_result["answer"]
    assert sse_result["citations"] == [school["evidence_id"], offering["evidence_id"]]
    assert {(e["source"], e["type"], e["target"]) for e in trace["subgraph"]["edges"]} == {
        (school["entity_id"], "OFFERS", offering["entity_id"]),
    }
    assert sse_result["usage"] == {}


async def test_missing_specialization_preserves_overview_without_borrowing_other_major(resources):
    result = await resources.rag.query(
        "南京航空航天大学的办学特点及自动化（深空机器人方向）专业培养内容。",
        "school-program-missing",
    )
    assert [e["field_path"] for e in result["evidence"]] == ["intro"]
    assert result["retrieval_trace"]["school_program"]["program_status"] == "no_offering"
    assert "没有匹配到本校的相应专业开设记录" in result["answer"]
    assert "missing_school_offering_description" in result["degraded_reasons"]
