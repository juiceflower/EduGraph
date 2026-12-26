"""多轮追问的确定性指代消解；不额外消耗 LLM，且在轨迹中完整透明地展示改写结果。"""

import re

from pydantic import BaseModel, ConfigDict, Field


class EntityRef(BaseModel):
    model_config = ConfigDict(extra="ignore")
    entity_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    type: str = Field(default="University", max_length=40)


class HistoryTurn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    query: str = Field(min_length=1, max_length=300)
    entities: list[EntityRef] = Field(default_factory=list, max_length=6)


SINGULAR_PRONOUNS = ("这所学校", "这所大学", "这所高校", "该高校", "该校", "本校", "这个专业", "该专业", "它")
PLURAL_PRONOUNS = ("这两所学校", "这两所大学", "这两所高校", "这两所", "两所学校", "两校", "它们")
ELLIPTICAL_TRIGGERS = (
    "对比一下",
    "比较一下",
    "历史分数",
    "录取分数",
    "最低分",
    "哪些专业",
    "哪些学科",
    "有什么特色",
    "办学特色",
    "在哪",
    "地址",
    "学科层级",
    "怎么样",
)


def rewrite_with_history(
    query: str,
    history: list[HistoryTurn] | None,
    explicit_entity: dict | None = None,
) -> tuple[str, list[dict], bool]:
    """结合最近轮次的已验证实体改写指代词或省略追问。"""
    if not history:
        return query, [], False

    # 收集最近轮次出现的实体（优先最近一轮的高校与专业）。
    recent_entities: list[dict] = []
    seen: set[str] = set()
    for turn in reversed(history[-4:]):
        for ent in turn.entities:
            if ent.entity_id not in seen and ent.type in (
                "University",
                "MajorConcept",
                "MajorOffering",
                "SubDiscipline",
                "MainDiscipline",
            ):
                seen.add(ent.entity_id)
                recent_entities.append(ent.model_dump())
        if len(recent_entities) >= 4:
            break
    if not recent_entities:
        return query, [], False

    universities = [e for e in recent_entities if e["type"] == "University"]
    primary = explicit_entity or (universities[0] if universities else recent_entities[0])
    rewritten = query
    inherited: list[dict] = []

    # 1. 前者 / 后者指代
    if len(universities) >= 2:
        if "前者" in rewritten:
            rewritten = rewritten.replace("前者", universities[0]["name"])
            inherited.append(universities[0])
        if "后者" in rewritten:
            rewritten = rewritten.replace("后者", universities[1]["name"])
            inherited.append(universities[1])

    # 2. 复数指代（这两所 / 两校 / 它们）
    if len(universities) >= 2:
        pair_label = f"{universities[0]['name']}和{universities[1]['name']}"
        for token in PLURAL_PRONOUNS:
            if token in rewritten:
                rewritten = rewritten.replace(token, pair_label)
                inherited.extend(universities[:2])
                break

    # 3. 单数指代（它 / 该校 / 这所学校 / 这个专业）
    for token in SINGULAR_PRONOUNS:
        if token in rewritten:
            target = (
                next((e for e in recent_entities if e["type"] in ("MajorConcept", "MajorOffering")), primary)
                if "专业" in token
                else primary
            )
            rewritten = rewritten.replace(token, target["name"])
            inherited.append(target)
            break

    # 4. 省略主语的短追问（如“那历史分数呢？”“和复旦大学对比一下”）
    has_explicit_school = bool(re.search(r"[\u4e00-\u9fff]{2,20}(大学|学院|专科学校)", rewritten))
    if rewritten == query and len(query) <= 28:
        if re.match(r"^(?:那)?(?:和|与|跟)[\u4e00-\u9fffA-Za-z]{2,20}(?:比|对比|比较)", query):
            rewritten = f"{primary['name']}{query}"
            inherited.append(primary)
        elif not has_explicit_school and any(trigger in query for trigger in ELLIPTICAL_TRIGGERS):
            rewritten = f"{primary['name']}：{query}"
            inherited.append(primary)

    dedup_inherited = list({e["entity_id"]: e for e in inherited}.values())
    return rewritten, dedup_inherited, rewritten != query
