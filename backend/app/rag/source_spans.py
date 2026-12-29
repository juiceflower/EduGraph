"""Build and render bounded excerpts whose wording comes only from stored evidence."""

import re
from dataclasses import asdict, dataclass

from pydantic import BaseModel, ConfigDict, Field

from app.rag.contracts import Evidence
from app.rag.text_search import lexical_terms

# The source imports can contain layout newlines in the middle of a single sentence.
_SENTENCE = re.compile(r"[^。！？!?]+(?:[。！？!?]+[”」』]?)?")
_BOILERPLATE = re.compile(
    r"请问|请根据|帮我|简要|详细|介绍一下|介绍|说说|历史资料|已有资料|检索资料|历史简介|根据|用.{1,3}点"
)
_GENERAL_INTRO = frozenset({"简介", "特色", "办学", "概况", "优势", "定位", "怎么样", "是怎样的"})
_HISTORY_INTENTS = (
    (r"原址|旧址|最初.{0,22}(?:城市|办学)|早期.{0,18}(?:办学|校址)|建校(?:时|地点)",
     r"初创于|创建于|创办于|建校于|迁址|原址|旧址"),
    (r"办学起点|创校|建校|创建日期|创办时间|开办时间|始建", r"始建|创办|创建|初创|建校|肇始|创立"),
    (r"渊源|源头|前身|发展而来|叫什么名字|最早使用什么名字|早期名称", r"前身|起源|源[自于]|原名|始为|初名|肇始|曾用"),
    (r"筹建|援建|哪些学校支持", r"援建|支援|支持.{0,15}建设"),
)


@dataclass(frozen=True)
class SourceSpan:
    evidence_id: str
    start: int
    end: int


class SpanSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    spans: list[str] = Field(max_length=6)


def display_text(text: str) -> str:
    return text.replace("[", "【").replace("]", "】").replace("*", "＊")


def _layout_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def traceable(evidence: Evidence, version: str) -> bool:
    return bool(evidence.source_record_id.strip() and evidence.text.strip() and evidence.data_version == version)


def reference_span(evidence: Evidence, exact_name: str) -> SourceSpan | None:
    for match in _SENTENCE.finditer(evidence.text):
        if exact_name in match[0] and len(match[0]) <= 450:
            return SourceSpan(evidence.evidence_id, match.start(), match.end())
    return None


def span_candidates(query: str, evidence: list[Evidence]) -> dict[str, SourceSpan]:
    focus = _BOILERPLATE.sub(" ", query)
    for title in sorted({item.title for item in evidence}, key=len, reverse=True):
        focus = focus.replace(title, " ")
    terms = lexical_terms(focus)
    intro = any(word in focus for word in _GENERAL_INTRO) or not terms
    specific = any(word in focus for word in ("校长", "宿舍", "网", "奖学金", "课程", "手机", "学费", "分数", "位次"))
    requested_years = set(re.findall(r"(?<!\d)(?:18|19|20)\d{2}年", query))
    history_patterns = [pattern for intent, pattern in _HISTORY_INTENTS if re.search(intent, focus)]
    ranked: list[tuple[int, str, SourceSpan]] = []
    seen = set()

    for item in evidence:
        if item.field_path not in ("intro", "description") or item.source_kind not in ("text", "derived_entity"):
            continue
        if item.source_kind == "derived_entity" and item.entity_type != "MajorConcept":
            continue
        prefix = len(item.title) + 1 if item.text.startswith(item.title + "：") else 0
        for match in _SENTENCE.finditer(item.text, prefix):
            stripped = match[0].strip()
            if not 5 <= len(stripped) <= 350 or (item.entity_id, stripped) in seen:
                continue
            content = _layout_text(stripped)
            if requested_years and not any(year in re.sub(r"\s+", "", content) for year in requested_years):
                continue
            historical_match = item.field_path == "intro" and any(re.search(pattern, content) for pattern in history_patterns)
            if history_patterns and not historical_match:
                continue
            overlap = len(terms & lexical_terms(content))
            if (
                overlap < (2 if specific else 1) and not historical_match
                and not (intro and not specific and item.field_path == "intro")
            ):
                continue
            start = match.start() + len(match[0]) - len(match[0].lstrip())
            ranked.append((overlap, item.entity_id, SourceSpan(item.evidence_id, start, start + len(stripped))))
            seen.add((item.entity_id, stripped))

    # Preserve an opportunity for each entity before spending the bounded selector budget on duplicates.
    ranked.sort(key=lambda row: -row[0])
    best_by_entity = {}
    for _, entity_id, span in ranked:
        best_by_entity.setdefault(entity_id, span)
    ordered = dict.fromkeys([*best_by_entity.values(), *(span for _, _, span in ranked)])
    by_id = {item.evidence_id: item for item in evidence}
    candidates = {}
    remaining_bytes = 6000
    for span in ordered:
        item = by_id[span.evidence_id]
        size = len((item.title + item.text[span.start:span.end]).encode("utf-8")) + 80
        if size <= remaining_bytes:
            candidates[f"S{len(candidates) + 1}"] = span
            remaining_bytes -= size
        if len(candidates) >= 12:
            break
    return candidates


def parse_selection(raw: str, candidates: dict[str, SourceSpan]) -> list[SourceSpan]:
    choice = SpanSelection.model_validate_json(raw)
    if any(identifier not in candidates for identifier in choice.spans):
        raise ValueError("selection outside evidence")
    return [candidates[identifier] for identifier in dict.fromkeys(choice.spans)]


def render_spans(spans: list[SourceSpan], evidence: list[Evidence], *, fallback: bool = False) -> str:
    if not spans:
        return "现有资料没有足够相关的内容可核对，请补充具体学校、专业或要查的事项。"
    by_id = {item.evidence_id: item for item in evidence}
    lines = [
        "以下是可核对的历史资料摘录。"
        if not fallback else "生成服务暂时不可用。以下为历史资料摘录，不是完整的综合回答。"
    ]
    for span in spans:
        item = by_id[span.evidence_id]
        if not 0 <= span.start < span.end <= len(item.text):
            raise ValueError("source span outside evidence")
        title = display_text(item.title)
        if item.entity_type == "MajorConcept":
            title += "（通用专业资料）"
        quote = display_text(_layout_text(item.text[span.start:span.end]))
        lines.append(f"**{title}**\n「{quote}」 [{item.evidence_id}]")
    return "\n\n".join(lines)


def span_audit(spans: list[SourceSpan], evidence: list[Evidence]) -> dict:
    items = {item.evidence_id: item for item in evidence}
    return {
        "method": "source_spans" if spans else "abstained",
        "checked_claims": len(spans),
        "supported_claims": len(spans),
        "support_ratio": 1.0 if spans else None,
        "spans": [
            {**asdict(span), "source_record_id": items[span.evidence_id].source_record_id}
            for span in spans
        ],
    }
