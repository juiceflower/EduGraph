"""冻结前测试评分边界，避免只凭一个数字或同一证据重复计数。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval/phase31"))
from common import answer_score, supported


def test_joint_support_needs_every_group():
    f = {"joint_groups": [["a", "a2"], ["b"]]}
    assert not supported(f, {"a"})
    assert supported(f, {"a2", "b"})


def test_numeric_score_requires_subject_conditions_and_correct_citation():
    f = {
        "entity_id": "u",
        "entity_name": "示例大学",
        "field": "score",
        "expected_fact": 601.0,
        "conditions": {
            "year": 2018,
            "province_name": "贵州",
            "category": "理科",
            "batch": "本科批",
            "enrollment_type": "普通类",
        },
        "acceptable_evidence_ids": ["s1"],
    }
    q = {"question_type": "score", "answerability": "answerable", "required_facts": [f]}
    good = "示例大学2018年贵州理科本科批普通类最低分601分 [s1]"
    assert answer_score(q, good, [{"evidence_id": "s1"}])["closed_correct"]
    assert not answer_score(q, good.replace("2018", "2019"), [{"evidence_id": "s1"}])["closed_correct"]
    assert not answer_score(q, good.replace("[s1]", "[city]"), [{"evidence_id": "city"}])["closed_correct"]
    assert not answer_score(q, "最低分601 [s1]", [{"evidence_id": "s1"}])["closed_correct"]
