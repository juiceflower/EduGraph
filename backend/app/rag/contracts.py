"""证据契约与确定性检索算法，不依赖本地模型包，便于单元测试。"""

import hashlib
from typing import Literal

from pydantic import BaseModel, Field


class SourceRecord(BaseModel):
    role: str
    record_id: str
    source_record_id: str | None = None


class Evidence(BaseModel):
    evidence_id: str
    entity_id: str
    entity_type: str
    title: str
    text: str
    source_record_id: str
    field_path: str
    data_version: str
    source_url: str | None = None
    source_kind: str = "text"
    source_records: list[SourceRecord] = Field(default_factory=list)
    source_scope: Literal["shared", "school_attributed", "catalog_entry"] | None = None
    document_id: str | None = None
    source_start: int | None = None
    source_end: int | None = None


class Route(BaseModel):
    kind: Literal[
        "entity_lookup",
        "score_lookup",
        "graph_relation",
        "graph_reasoning",
        "fractional_lookup",
        "semantic_qa",
        "comparison",
        "program_discovery",
        "clarify",
        "insufficient_evidence",
    ]
    entities: list[dict] = Field(default_factory=list)
    filters: dict = Field(default_factory=dict)
    reason: str = ""


class RagAnswer(BaseModel):
    answer: str
    route: str
    entities: list[dict]
    citations: list[str]
    evidence: list[Evidence]
    retrieval_trace: dict
    timings: dict[str, float]
    usage: dict
    data_version: str
    degraded_reasons: list[str]


def stable_chunk_id(entity_id, field_path, ordinal, text, version):
    # 加入文本和切片协议；内容变化后旧证据不冒充同一条记录。
    value = f"{version}|tok300-overlap50-v1|{entity_id}|{field_path}|{ordinal}|{text}"
    return hashlib.sha256(value.encode("utf8")).hexdigest()


def rrf(channels: list[list[str]], k: int = 60):
    scores = {}
    for channel in channels:
        # 通道内先去重，否则重复候选会无故获得更大权重。
        for rank, identifier in enumerate(dict.fromkeys(channel), 1):
            scores[identifier] = scores.get(identifier, 0) + 1 / (k + rank)
    return sorted(scores, key=lambda key: (-scores[key], key))


def citation_ids(answer: str, valid: set[str]):
    import re

    if answer.count("[") != answer.count("]"):
        raise ValueError("引用括号未闭合")

    cited = list(dict.fromkeys(re.findall(r"\[([^\[\]\n]+)\]", answer)))
    if any(identifier not in valid for identifier in cited):
        raise ValueError("回答包含本次证据集合之外的引用")
    return cited


def token_chunks(tokenizer, text, prefix="", target=300, overlap=50):
    """优先保持句段完整，超长句才切 token；显式预算前缀和特殊 token。"""
    import re

    budget = min(target, 480 - len(tokenizer.encode(prefix, add_special_tokens=False)))
    if budget <= overlap:
        raise ValueError("实体前缀超过切片预算")
    if getattr(tokenizer, "is_fast", False):
        # 用 offset 切原文，不 decode 中文 WordPiece，否则逐字空格会破坏中文全文索引。
        offsets = tokenizer(text, add_special_tokens=False, return_offsets_mapping=True)["offset_mapping"]
        result = []
        start = 0
        while start < len(offsets):
            end = min(start + budget, len(offsets))
            if end < len(offsets):
                for boundary in range(end, max(start + overlap, end - 60), -1):
                    if text[offsets[boundary - 1][1] - 1 : offsets[boundary - 1][1]] in "。！？；\n":
                        end = boundary
                        break
            result.append(prefix + text[offsets[start][0] : offsets[end - 1][1]])
            if end == len(offsets):
                break
            start = max(start + 1, end - overlap)
        return list(dict.fromkeys(result))
    current = []
    chunks = []
    for sentence in re.split(r"(?<=[。！？；\n])", text):
        tokens = tokenizer.encode(sentence, add_special_tokens=False)
        while tokens:
            room = budget - len(current)
            current.extend(tokens[:room])
            tokens = tokens[room:]
            if len(current) >= budget:
                chunks.append(prefix + tokenizer.decode(current, skip_special_tokens=True))
                current = current[-overlap:]
        # 仅在段句边界且已达到目标的 80% 时提早输出，减少不必要的截断。
        if len(current) >= budget * 0.8:
            chunks.append(prefix + tokenizer.decode(current, skip_special_tokens=True))
            current = current[-overlap:]
    if current and (not chunks or len(current) > overlap):
        chunks.append(prefix + tokenizer.decode(current, skip_special_tokens=True))
    return list(dict.fromkeys(chunks))
