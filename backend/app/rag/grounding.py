"""查询维度分解、按(实体×维度)槽位分配证据，以及引用声明级事实支撑度检查。"""

import re

from app.rag.contracts import Evidence
from app.rag.school_location import HISTORICAL_PLACE

FACET_KEYWORDS: dict[str, tuple[str, ...]] = {
    "location": ("在哪", "城市", "省份", "地点", "地域", "地址", "坐落", "地处", "位置"),
    "history": (
        "校史", "历史", "沿革", "前身", "发展", "建校", "创办", "合并", "更名", "原名",
        "起点", "源头", "渊源", "创建", "筹建", "最早使用", "早期叫",
    ),
    "profile": ("特色", "定位", "办学", "侧重", "优势", "简介", "概况", "培养", "科研", "师资"),
    "discipline": ("学科", "大类", "小类", "隶属", "层级", "重点学科"),
    "major": ("专业", "开设", "学位", "学制", "课程"),
    "score": ("分数", "位次", "录取", "投档", "最低分", "一分一段"),
}

FACET_QUERY_HINTS: dict[str, str] = {
    "location": "所在省份 城市 地址 地域",
    "history": "历史沿革 建校 创办 前身 发展历程",
    "profile": "办学定位 办学特色 优势 学科特色 培养目标",
    "discipline": "学科 重点学科 学科门类",
    "major": "开设专业 特色专业 培养内容",
    "score": "历史录取 最低分 位次",
}


def detect_facets(query: str) -> list[str]:
    found = [facet for facet, words in FACET_KEYWORDS.items() if any(w in query for w in words)]
    if HISTORICAL_PLACE.search(query) and not any(word in query for word in ("特色", "定位", "概况", "优势")):
        found = [facet for facet in found if facet != "profile"]
    return found or ["profile"]


def build_subqueries(query: str, entities: list[dict], facets: list[str]) -> list[dict]:
    """为多实体对比或复合维度问题生成原子子查询计划，供分实体×维度并行召回。"""
    targets = [e for e in entities if e["type"] in ("University", "MajorOffering", "MajorConcept")][:4]
    if not targets:
        return [{"entity_id": None, "entity_name": None, "facet": facets[0], "subquery": query}]
    subqueries: list[dict] = []
    for ent in targets:
        for facet in facets:
            hint = FACET_QUERY_HINTS.get(facet, "")
            subqueries.append(
                {
                    "entity_id": ent["entity_id"],
                    "entity_name": ent["name"],
                    "facet": facet,
                    "subquery": f"{ent['name']} {hint}".strip(),
                }
            )
    return subqueries


def _evidence_matches_facet(ev: Evidence, facet: str) -> bool:
    if facet == "location":
        return ev.field_path == "LOCATED_IN" or any(
            w in ev.text for w in ("位于", "坐落", "地处", "地址", "初创于", "迁址", "province_name", "city_name")
        )
    if facet == "discipline":
        return (
            ev.field_path in ("HAS_DISCIPLINE", "discipline_path")
            or (ev.field_path == "relationship" and ("HAS_DISCIPLINE" in ev.text or "BELONGS_TO" in ev.text))
            or "学科" in ev.text
        )
    if facet == "major":
        return ev.field_path in ("OFFERS", "INSTANCE_OF", "description") or "专业" in ev.text
    if facet == "score":
        return ev.field_path in ("lowScore", "major_score", "fractional")
    if facet == "history":
        return any(w in ev.text for w in ("始建", "创办", "建于", "初创", "创建", "成立", "前身", "更名", "合并", "发端"))
    return ev.field_path in ("intro", "description", "community_summary") and any(
        w in ev.text for w in ("特色", "办学", "培养", "定位", "坚持", "侧重", "科研", "学科", "教育", "师资", "研究")
    )


def missing_facet_queries(
    query: str, entities: list[dict], facets: list[str], evidence: list[Evidence]
) -> list[dict]:
    """仅补缺失的描述维度。分数走专用结构化查询，学科/专业优先走已知图关系。"""
    return [
        slot
        for slot in build_subqueries(query, entities, facets)
        if slot["entity_id"]
        and slot["facet"] in ("profile", "history", "location")
        and not any(
            ev.entity_id == slot["entity_id"] and _evidence_matches_facet(ev, slot["facet"])
            for ev in evidence
        )
    ]


def facet_supported(evidence: Evidence, facet: str) -> bool:
    return _evidence_matches_facet(evidence, facet)


def facet_coverage(query: str, entities: list[dict], facets: list[str], selected: list[Evidence]) -> list[dict]:
    """Satisfying a slot requires evidence for its entity and facet in the final context."""
    slots = build_subqueries(query, entities, facets)
    return [
        {
            **slot,
            "evidence_ids": [
                item.evidence_id for item in selected
                if (slot["entity_id"] is None or item.entity_id == slot["entity_id"])
                and facet_supported(item, slot["facet"])
            ],
        }
        for slot in slots
    ]


def allocate_faceted(
    evidence: list[Evidence],
    target_entities: list[str],
    facets: list[str],
    budget: int = 6,
) -> list[Evidence]:
    """按 (目标实体 × 问题维度) 保底分配槽位，避免单一长文本挤掉结构化属性或对比另一方。"""
    unique = list({e.evidence_id: e for e in evidence}.values())
    if not unique:
        return []
    if len(target_entities) <= 1 and len(facets) <= 1:
        return unique[:budget]

    selected: list[Evidence] = []
    used: set[str] = set()

    def take(candidate: Evidence | None):
        if candidate and candidate.evidence_id not in used and len(selected) < budget:
            selected.append(candidate)
            used.add(candidate.evidence_id)

    # 第一轮：优先保留跨实体图对比/社区聚合证据（如共同学科、差异学科）
    for ev in unique:
        if ev.field_path in ("graph_set_compare", "community_summary", "fractional", "multi_hop_filter"):
            take(ev)

    # 第二轮：每个目标实体的每个关键维度保底 1 条
    for facet in facets:
        for uid in target_entities:
            match = next(
                (
                    e
                    for e in unique
                    if e.evidence_id not in used and e.entity_id == uid and _evidence_matches_facet(e, facet)
                ),
                None,
            )
            take(match)

    # 第三轮：按实体轮转补满剩余预算
    pools = [
        [e for e in unique if e.entity_id == uid and e.evidence_id not in used] for uid in target_entities
    ]
    while len(selected) < budget and any(pools):
        for pool in pools:
            if pool and len(selected) < budget:
                take(pool.pop(0))

    # 第四轮：补足其他辅助/桥梁证据（如曾用名第一跳证据或非目标实体关联证据）
    for ev in unique:
        take(ev)
    return selected[:budget]


def _normalize_tokens(text: str) -> tuple[set[str], set[str]]:
    """提取中文二元片段与关键数字，用于轻量声明级支撑度校验。"""
    numbers = set(re.findall(r"\d+(?:\.\d+)?", text))
    clean = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text).lower()
    bigrams = {clean[i : i + 2] for i in range(max(0, len(clean) - 1))}
    return bigrams, numbers


def verify_grounding(answer: str, evidence: list[Evidence]) -> dict:
    """声明级引用支撑检查：核对每条带引用陈述的关键词与数字是否确实出现在所引证据中。"""
    ev_map = {e.evidence_id: e for e in evidence}
    # 按换行或句末标点拆分，但保留紧跟句号后的尾随引用（如“创办于1898年。[e1]”）
    segments = [s.strip() for s in re.split(r"(?<=[。；;])(?!\s*\[)|\n+", answer) if s.strip()]
    checked = 0
    supported = 0
    flagged: list[dict] = []

    for seg in segments:
        cited_ids = [cid for cid in re.findall(r"\[([^\[\]\n]+)\]", seg) if cid in ev_map]
        if not cited_ids:
            continue
        claim_text = re.sub(r"\[[^\[\]\n]+\]", "", seg).strip()
        if len(claim_text) < 4:
            continue
        checked += 1
        combined_ev = " ".join(f"{ev_map[cid].title} {ev_map[cid].text}" for cid in cited_ids)
        claim_bi, claim_nums = _normalize_tokens(claim_text)
        ev_bi, ev_nums = _normalize_tokens(combined_ev)
        # 过滤掉纯条目编号（如“1”“2”“3”）以免误判
        substantive_nums = {n for n in claim_nums if len(n) >= 2}
        missing_nums = [n for n in substantive_nums if n not in ev_nums and n not in combined_ev]
        overlap = (len(claim_bi & ev_bi) / max(1, len(claim_bi))) if claim_bi else 1.0
        is_supported = overlap >= 0.22 and not missing_nums
        if is_supported:
            supported += 1
        else:
            flagged.append(
                {
                    "claim": claim_text[:120],
                    "citations": cited_ids,
                    "overlap": round(overlap, 3),
                    "missing_numbers": missing_nums,
                }
            )

    ratio = round(supported / checked, 4) if checked else 1.0
    return {
        "checked_claims": checked,
        "supported_claims": supported,
        "support_ratio": ratio,
        "flagged_claims": flagged[:5],
    }
