"""一分一段原始 JSON 的保守解析：分数、人数、累计人数不能混为一谈。"""

import re


def number(value):
    """只接受非负整数；--、空字符串等历史缺失标记保持 None。"""
    text = str(value).strip()
    return int(text) if re.fullmatch(r"\d+", text) else None


def bands(detail):
    rows = []
    for label, raw in detail.items():
        if not isinstance(raw, dict):
            continue
        text = str(label).strip()
        # 艺术/体育类存在78.1等小数分段；人数仍用整数，不能把小数分数当缺失。
        numeric = r"\d+(?:\.\d+)?"
        interval = re.fullmatch(rf"({numeric})\s*[-—~～]\s*({numeric})", text)
        low = high = float(text) if re.fullmatch(numeric, text) else None
        if interval:
            low, high = sorted(map(float, interval.groups()))
        rows.append(
            {
                "score_label": text,
                "score_low": low,
                "score_high": high,
                "count": number(raw.get("num")),
                "cumulative": number(raw.get("total")),
                "rank_range": raw.get("rank_range"),
                "batch": raw.get("batch_name"),
                # 原库 rank 在该表中实际上是分数；保留原始字段，绝不把它展示为位次。
                "raw": raw,
            }
        )
    return sorted(rows, key=lambda r: (r["score_low"] is not None, r["score_low"] or -1), reverse=True)
