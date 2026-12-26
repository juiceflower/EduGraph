"""迁移功能的领域含义与真实数据库回归，不以 Mock 数据代替上线数据。"""

import pytest

from app.data.fractional import bands
from app.repositories.exploration import ExplorationRepository


def test_fractional_rank_is_not_position_and_missing_is_not_zero():
    row = bands({"390": {"rank": "390", "num": "87", "total": "37541", "rank_range": "37455-37541"}})[0]
    assert row["score_low"] == 390 and row["count"] == 87 and row["cumulative"] == 37541
    assert row["raw"]["rank"] == "390" and row["rank_range"] == "37455-37541"
    missing = bands({"--": {"num": "--", "total": ""}})[0]
    assert missing["score_low"] is missing["count"] is missing["cumulative"] is None


def test_fractional_intervals_are_conservative():
    rows = bands({"700-750": {"num": "1"}, "650以上": {"num": "2"}, "500": None})
    assert len(rows) == 2 and rows[0]["score_low"] == 700 and rows[0]["score_high"] == 750
    assert rows[1]["score_low"] is None


def test_fractional_decimal_sports_and_arts_scores():
    rows = bands({"78.1": {"num": "12", "total": "345"}, "80.5-90.5": {"num": "20"}})
    assert rows[0]["score_low"] == 80.5 and rows[0]["score_high"] == 90.5
    assert rows[1]["score_low"] == 78.1 and rows[1]["count"] == 12


@pytest.mark.integration
async def test_real_map_admissions_and_fractional(resources):
    repo = ExplorationRepository(resources.graph, resources.settings.neo4j_database)
    provinces = await repo.provinces()
    assert sum(r["count"] for r in provinces) == 2889
    schools = await repo.schools()
    assert len(schools) == 2348
    conditions = await repo.conditions(schools[0]["entity_id"])
    assert conditions and all(r["province_id"] for r in conditions)
    major_schools = await repo.schools(True)
    assert len(major_schools) == 1922
    offerings = await repo.offerings(major_schools[0]["entity_id"])
    assert offerings
    combination = (await repo.conditions(major_schools[0]["entity_id"], offerings[0]["entity_id"]))[0]
    scores = await repo.major_scores(
        offerings[0]["entity_id"],
        combination["province_id"],
        combination["category"],
        combination["batch"],
        combination["year"],
        "",
        50,
    )
    assert scores["items"]
    tables = await repo.fractional_coverage()
    assert len(tables) == 449
    first = await repo.fractional(tables[0]["table_id"], None, 0, 50)
    assert first["total_count"] == tables[0]["row_count"]
    assert len(first["items"]) == 50 and first["next_offset"] == 50
    score = first["items"][0]["score_low"]
    exact = await repo.fractional(tables[0]["table_id"], score, 0, 50)
    assert exact["items"] and all(r["score_low"] <= score <= r["score_high"] for r in exact["items"])
    assert (await repo.fractional(tables[0]["table_id"], 999, 0, 50))["items"] == []
