"""相同字节预算下保留每个已选实体，避免按顺序塞满导致后一个高校被截掉。"""

from app.rag.contracts import Evidence


def bounded_context(evidence: list[Evidence], budget=6000):
    unique = list({e.evidence_id: e for e in evidence}.values())
    if not unique:
        return [], ""
    overhead = sum(len(f"[{e.evidence_id}] {e.title}：\n".encode()) for e in unique)
    if overhead >= budget:
        raise ValueError("证据标识超过上下文预算")
    share = (budget - overhead) // len(unique)
    result, parts = [], []
    for e in unique:
        text = e.text
        if len(text.encode()) > share:
            text = text.encode()[:share].decode("utf8", errors="ignore")
            boundary = max(text.rfind("。"), text.rfind("；"), text.rfind("\n"))
            if boundary > len(text) // 2:
                text = text[: boundary + 1]
        trimmed = e.model_copy(update={"text": text})
        result.append(trimmed)
        parts.append(f"[{e.evidence_id}] {e.title}：{text}")
    context = "\n".join(parts)
    assert len(context.encode()) <= budget
    return result, context
