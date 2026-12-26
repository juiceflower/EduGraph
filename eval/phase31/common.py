"""独立评测基础工具：只读事实来源、逐事实评分、持久化费用账本。"""

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(Path(path).read_text(encoding="utf8"))


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")


def norm(value):
    return re.sub(r"\s+", "", str(value)).replace("％", "%")


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def text_facts(entity, count=2):
    """句段来自数据库原文，不调用被测系统；属于机器标注，需人工复核。"""
    sentences = re.split(r"(?<=[。！？；])", entity.get("description", ""))
    selected = [norm(s) for s in sentences if 20 <= len(norm(s)) <= 180]
    if not selected:
        selected = [norm(entity.get("description", ""))[:120]]
    return selected[:count]


def fact(entity, key, value, chunks, source=None, conditions=None):
    uid = entity["entity_id"]
    matches = [c["chunk_id"] for c in chunks if c["entity_id"] == uid and norm(value) in norm(c["text"])]
    if key in ("city_name", "province_name", "degree", "duration"):
        matches.append("fact-" + uid)
    return {
        "fact_id": digest([uid, key, value, conditions])[:24],
        "entity_id": uid,
        "entity_name": entity["name"],
        "field": key,
        "expected_fact": value,
        "acceptable_evidence_ids": sorted(set(matches)),
        "support": "any",
        "source_record_ids": [source or entity.get("source_record_id", uid)],
        "conditions": conditions or {},
        "data_version": entity["data_version"],
    }


def supported(f, identifiers):
    groups = f.get("joint_groups")
    if groups:
        return all(bool(set(group) & identifiers) for group in groups)
    return bool(set(f["acceptable_evidence_ids"]) & identifiers)


def evidence_score(question, evidence):
    facts = question["required_facts"]
    if not facts:
        return {"multi_fact_recall": None, "all_facts": None, "entity_coverage": None, "mrr": None}
    ids = [e["evidence_id"] if isinstance(e, dict) else e.evidence_id for e in evidence]
    texts = {
        e["evidence_id"] if isinstance(e, dict) else e.evidence_id: e["text"]
        if isinstance(e, dict)
        else e.text
        for e in evidence
    }
    # Context截断之后ID仍在，必须检查被送入上下文的文本是否仍包含必需事实。
    hits = [
        supported(f, set(ids))
        and any(
            eid in f["acceptable_evidence_ids"]
            and any(
                norm(target) in norm(text) for target in f.get("acceptable_fact_texts", [f["expected_fact"]])
            )
            for eid, text in texts.items()
        )
        for f in facts
    ]
    required = {f["entity_id"] for f in facts}
    covered = {f["entity_id"] for f, hit in zip(facts, hits, strict=True) if hit}
    return {
        "multi_fact_recall": sum(hits) / len(hits),
        "all_facts": all(hits),
        "entity_coverage": len(covered) / len(required),
        "fact_hits": hits,
        "mrr": max(
            (1 / (i + 1) for i, eid in enumerate(ids) if any(supported(f, {eid}) for f in facts)), default=0
        ),
    }


def answer_score(question, answer, evidence, route=None):
    """自动判分是保守的事实约束检查；开放描述不冒充人工支持性评分。"""
    facts = question["required_facts"]
    if question["answerability"] != "answerable":
        refusal = bool(
            re.search(r"不足|不能|无法|没有|未找到|缺少|请.*(?:补充|提供|指定|明确)|请核对|请.*全称", answer)
        )
        # 路由与正文共同约束，不能只出现一个拒答词就算正确。
        expected = question["acceptable_routes"]
        result = refusal and (route in expected if route else False)
        return {"closed_correct": result, "review_status": "machine_rule", "wrong_refusal": False}
    if question["question_type"] in ("semantic", "comparison"):
        return {
            "closed_correct": None,
            "review_status": "pending_human",
            "wrong_refusal": bool(re.search(r"^当前知识库没有|^生成结果包含", answer)),
        }

    def match(f):
        target = norm(f["expected_fact"])
        if f["field"] in ("score", "rank"):
            from decimal import Decimal

            # 分数601与601.0等价，且排除引用ID中的数字；单位和字段方向不能互换。
            clean = re.sub(r"\[[^\]]*\]", "", answer)
            values = re.findall(r"(?<![\da-f])\d+(?:\.\d+)?(?![\da-f])", clean)
            if not any(Decimal(v) == Decimal(str(f["expected_fact"])) for v in values):
                return False
            # 数字和主体、全部录取条件必须同时正确；只匹配一个分数不算正确。
            return norm(f["entity_name"]) in norm(answer) and all(
                norm(v) in norm(answer) for v in f["conditions"].values()
            )
        return target in norm(answer) and norm(f["entity_name"]) in norm(answer)

    valid_ids = {e["evidence_id"] for e in evidence}
    citations = re.findall(r"\[([^\[\]\n]+)\]", answer)
    legal = (
        bool(citations) and all(e in valid_ids for e in citations) and answer.count("[") == answer.count("]")
    )
    references_support = all(supported(f, set(citations)) for f in facts)
    return {
        "closed_correct": all(match(f) for f in facts) and legal and references_support,
        "review_status": "machine_rule",
        "wrong_refusal": bool(re.search(r"^当前知识库没有|^生成结果包含", answer)),
    }
