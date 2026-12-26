"""Pure normalization of public legacy graph records; no database I/O."""

import hashlib
import html
import json
import re
import unicodedata
import uuid
from pathlib import Path
from typing import Any

NAMESPACE = uuid.UUID("2ad62fcf-d0b0-4212-a946-900d68801f72")
EMPTY = {"", "-", "--", "暂无", "暂无数据", "暂无详情", "none", "null"}


def read_jsonl(path: Path) -> list[dict]:
    # str.splitlines() also splits valid U+2028/U+0085 characters inside JSON
    # strings. JSONL records are delimited by physical LF, so iterate the file.
    with path.open(encoding="utf8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf8")).hexdigest()


def entity_id(label: str, legacy_id: Any) -> str:
    if legacy_id is None:
        raise ValueError("Missing legacy identity")
    return str(uuid.uuid5(NAMESPACE, f"{label}:{legacy_id}"))


def normalized_name(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip()


def clean_text(value: Any) -> str:
    if not isinstance(value, str) or value.strip().lower() in EMPTY:
        return ""
    text = html.unescape(re.sub(r"<[^>]*>", " ", value))
    return re.sub(r"[ \t]+", " ", text).strip()


def parse_json(value: Any, expected: type, fallback: Any) -> tuple[Any, bool]:
    try:
        parsed = json.loads(value) if isinstance(value, str) else value
        if isinstance(parsed, expected):
            return parsed, True
    except (ValueError, TypeError):
        pass
    return fallback, False


def university_intro(value: Any) -> tuple[str, bool]:
    paragraphs, ok = parse_json(value, list, [])
    if not ok:
        return clean_text(value), False
    return "\n\n".join(t for p in paragraphs if (t := clean_text(p))), True


def valid_description(text: str) -> bool:
    return len(text) >= 40 and len(re.findall(r"[\u4e00-\u9fffA-Za-z]", text)) >= 10


def score_rank(raw: Any) -> dict[str, Any]:
    """Never compare raw strings; missing/invalid tokens stay nullable, never zero."""
    value = "" if raw is None else str(raw).strip()
    tokens = value.split("/")
    if len(tokens) > 2:
        return {"score": None, "rank": None, "parse_status": "invalid_format"}

    def number(token, maximum=None):
        if token.strip().lower() in EMPTY:
            return None, "missing"
        if not re.fullmatch(r"\d+", token.strip()):
            return None, "invalid"
        n = int(token)
        if n < 0 or (maximum is not None and n > maximum):
            return None, "out_of_range"
        return n, "ok"

    score, ss = number(tokens[0], 1000)
    rank, rs = number(tokens[1]) if len(tokens) == 2 else (None, "missing")
    status = "ok" if ss == rs == "ok" else "missing" if ss == rs == "missing" else "partial"
    if "invalid" in (ss, rs) or "out_of_range" in (ss, rs):
        status = "invalid_format"
    return {"score": score, "rank": rank, "parse_status": status}


def integer_or_none(value: Any) -> int | None:
    return int(value) if re.fullmatch(r"\d+", str(value or "")) else None
