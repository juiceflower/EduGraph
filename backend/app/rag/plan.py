"""可解释的检索计划；不读取评测集、不执行模型生成的查询语言。"""

import re
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.rag.contracts import Route

STRATEGY_VERSION = "graphrag-v8-context-catalogue"


class RetrievalPlan(BaseModel):
    version: str = STRATEGY_VERSION
    intent: str
    target_entities: list[str] = Field(default_factory=list)
    filters: dict = Field(default_factory=dict)
    channels: list[str] = Field(default_factory=list)
    facets: list[str] = Field(default_factory=list)
    scope: Literal["entity", "global"] = "entity"
    candidates: int = Field(20, ge=1, le=40)
    rrf_k: int = Field(60, ge=1)
    fusion_profile: str = "balanced"
    lexical_weight: float = Field(0.50, ge=0, le=1)
    vector_weight: float = Field(0.50, ge=0, le=1)
    rerank: bool = False
    graph: bool = False
    ppr_subgraph: bool = False
    ppr_evidence: bool = False
    graph_neighbor_rank: Literal["ppr", "hop"] = "ppr"
    facet_supplement: bool = False
    evidence_budget: int = Field(5, ge=1, le=8)
    supplement: bool = True
    exact_scope: bool = True
    per_entity_budget: bool = True
    reason: str = ""

    @model_validator(mode="after")
    def check_fusion_weights(self):
        if self.lexical_weight + self.vector_weight == 0:
            raise ValueError("至少需要一个有效检索权重")
        return self


def make_plan(query: str, route: Route, mode="adaptive", **overrides):
    from app.rag.grounding import detect_facets

    schools = [e for e in route.entities if e["type"] == "University"]
    targets = schools or [
        e
        for e in route.entities
        if e["type"] in ("MajorOffering", "MajorConcept", "MainDiscipline", "SubDiscipline")
    ]
    # 多实体全部保留到预算上限；超过4个目标应先追问，不能静默丢失学校。
    ids = list(dict.fromkeys(e["entity_id"] for e in targets))[:4]
    kind = route.kind
    facets = detect_facets(query)
    channels = []
    if kind not in ("clarify", "insufficient_evidence"):
        channels = {
            "entity_lookup": ["structured"],
            "score_lookup": ["score"],
            "graph_relation": ["graph"],
            "graph_reasoning": ["graph_ir"],
            "fractional_lookup": ["fractional"],
            "program_discovery": ["catalog_passages"],
        }.get(kind, ["text"])
    if kind == "comparison":
        # 对比题联合使用结构化属性 + 文本描述 + 图谱集合对比（真 Graph+Text 融合）
        channels = ["structured", "text", "graph_compare"] if len(schools) >= 2 else ["structured", "text"]
    if route.filters.get("school_program"):
        channels = ["school_program"]
    if route.filters.get("school_location"):
        channels = ["school_location"]
    if mode == "vector":
        channels = ["text"]
    if mode == "fixed":
        channels = ["score" if kind == "score_lookup" else "structured", "text", "graph"]

    budget = 5
    if kind in ("comparison", "graph_reasoning", "fractional_lookup", "program_discovery"):
        budget = 8
    elif kind == "semantic_qa" and (len(facets) >= 2 or route.filters.get("bridge_chunk_ids")):
        budget = 6

    fusion_profile, lexical_weight, vector_weight = "balanced", 0.50, 0.50
    if mode == "adaptive":
        if (
            route.filters.get("bridge_chunk_ids")
            or (ids and "history" in facets)
            or re.search(r'[“「\"]|\d{3,}|原文|原名|曾用名|全称|代码|术语|课程名', query)
        ):
            fusion_profile, lexical_weight, vector_weight = "exact_terms", 0.65, 0.35
        elif kind in ("semantic_qa", "comparison"):
            fusion_profile, lexical_weight, vector_weight = "descriptive", 0.40, 0.60

    plan = RetrievalPlan(
        intent=kind,
        target_entities=ids,
        filters=route.filters,
        channels=channels,
        facets=facets,
        scope="entity" if ids else "global",
        fusion_profile=fusion_profile,
        lexical_weight=lexical_weight,
        vector_weight=vector_weight,
        graph=("graph" in channels),
        ppr_subgraph=(
            mode != "vector"
            and bool(ids)
            and kind in ("semantic_qa", "comparison", "graph_relation", "entity_lookup")
        ),
        ppr_evidence=mode == "adaptive" and kind in ("comparison", "semantic_qa") and len(facets) >= 2,
        facet_supplement=mode == "adaptive" and kind in ("comparison", "semantic_qa") and len(facets) >= 2,
        rerank=(
            mode == "fixed"
            or (mode != "vector" and kind in ("semantic_qa", "comparison") and (not ids or len(facets) >= 2))
        ),
        evidence_budget=budget,
        reason="受控多跳图IR + 局部PPR子图 + 维度分解槽位分配；全局语义与多维度对比按需重排",
    )
    return RetrievalPlan.model_validate({**plan.model_dump(), **overrides})


def allocate(evidence, targets, budget=5, balanced=True):
    """先为每个目标留一个位置，再按类型轮转，避免强校/长简介占满上下文。"""
    unique = list({e.evidence_id: e for e in evidence}.values())
    if not balanced or len(targets) < 2:
        return unique[:budget]
    selected = []
    pools = [[e for e in unique if e.entity_id == uid] for uid in targets]
    while len(selected) < budget and any(pools):
        for pool in pools:
            if pool and len(selected) < budget:
                selected.append(pool.pop(0))
    selected.extend(e for e in unique if e.entity_id not in targets)
    return selected[:budget]
