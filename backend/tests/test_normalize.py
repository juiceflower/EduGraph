import json

import pytest

from app.data.normalize import entity_id, read_jsonl, score_rank, university_intro


@pytest.mark.parametrize(
    "raw,score,rank,status",
    [
        ("650/1200", 650, 1200, "ok"),
        (" 650 / 1200 ", 650, 1200, "ok"),
        ("650/-", 650, None, "partial"),
        ("-/1200", None, 1200, "partial"),
        ("-/-", None, None, "missing"),
        ("--", None, None, "missing"),
        (None, None, None, "missing"),
        ("650", 650, None, "partial"),
        ("600-650/10", None, 10, "invalid_format"),
        ("650/1/2", None, None, "invalid_format"),
        ("bad/20", None, 20, "invalid_format"),
        ("1201/20", None, 20, "invalid_format"),
    ],
)
def test_score_rank_is_nullable_and_never_string_sorted(raw, score, rank, status):
    assert score_rank(raw) == {"score": score, "rank": rank, "parse_status": status}


def test_jsonl_does_not_split_unicode_line_separator_inside_text(tmp_path):
    p = tmp_path / "records.jsonl"
    rows = [{"intro": "第一段\u2028第二段\u0085第三段"}, {"intro": "下一条"}]
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf8")
    assert read_jsonl(p) == rows


def test_json_intro_normalizes_and_reports_bad_json():
    assert university_intro('["<p>学校介绍</p>", "暂无数据"]') == ("学校介绍", True)
    assert university_intro("not-json") == ("not-json", False)
    assert entity_id("university", 0) == entity_id("university", 0)
    assert entity_id("major", 0) != entity_id("university", 0)
