import pytest

from app.rag.school_location import _history_excerpt, historical_subject


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("校史提到“京师大学堂”，现在叫什么，所在地在哪？", "京师大学堂"),
        ("北洋大学堂如今叫什么？", "北洋大学堂"),
        ("请查旧校名：大连工学院。对应的现校名是什么？", "大连工学院"),
        ("北京大学的前身是什么？", None),
    ],
)
def test_identify_explicit_historical_name(question, expected):
    assert historical_subject(question) == expected


def test_history_excerpt_keeps_relationship_and_complete_dates():
    text = "早期资料另见校史。1998年至2002年，数所学校并入淮海工学院。2019年学校更名为江苏海洋大学。随后扩展。"
    excerpt = _history_excerpt(text, text.index("淮海工学院"), "淮海工学院", "江苏海洋大学")
    assert excerpt == "1998年至2002年，数所学校并入淮海工学院。2019年学校更名为江苏海洋大学。"


async def test_historical_trace_keeps_old_name_and_location_without_matching_branch(resources):
    question = "校史里出现过“华东纺织工学院”。请查对应的现校名，并说明学校位于哪个省市。"
    r = resources.rag
    response = await r.query(question, "historical-location-json")
    frames = [event async for event in r.query_stream(question, "historical-location-stream")]
    assert frames[-1]["event"] == "done"
    assert frames[-1]["data"]["answer"] == response["answer"]
    assert [entity["name"] for entity in response["entities"]] == ["东华大学"]
    assert len(response["citations"]) == 2
    history, location = response["evidence"]
    assert history["field_path"] == "intro" and "华东纺织工学院" in history["text"]
    assert location["field_path"] == "properties" and "上海松江区" in location["text"]
    assert response["usage"] == {}
    assert response["retrieval_trace"]["subgraph"]["edges"][0]["type"] == "LOCATED_IN"


async def test_shared_historical_name_returns_separate_cited_schools(resources):
    response = await resources.rag.query(
        "校史里出现过“焦作路矿学堂”，对应的现校名和地点有哪些？", "historical-location-shared"
    )
    assert {entity["name"] for entity in response["entities"]} == {
        "河南理工大学",
        "中国矿业大学",
        "中国矿业大学（北京）",
    }
    assert len(response["citations"]) == 6
    assert "库内有 3 所高校" in response["answer"]


async def test_abbreviations_with_quotes_and_region_specific_clarification(resources):
    rag = resources.rag
    match = await rag.query("“南邮”对应哪所高校？一并给出校址所在城市。", "location-nanyou")
    assert match["route"] == "entity_lookup"
    assert "南京邮电大学" in match["answer"] and "江苏南京市" in match["answer"]
    ambiguous = await rag.query("“交大”在哪个城市？", "location-jiaoda")
    assert ambiguous["route"] == "clarify" and len(ambiguous["entities"]) >= 2 and not ambiguous["citations"]
    narrowed = await rag.query("西安的“交大”校址在哪儿？", "location-xian")
    assert [e["name"] for e in narrowed["entities"]] == ["西安交通大学"]
    assert "陕西西安市" in narrowed["answer"]
