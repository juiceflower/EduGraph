"""把确定性查询结果翻译成可阅读字段；仅改展示，不改证据正文和稳定标识。"""

import json


def evidence_text(evidence, filters=None):
    text = evidence["text"]
    field_path = evidence.get("field_path", "")
    if evidence.get("source_kind") == "graph" and field_path == "relationship":
        for raw, label in {
            "HAS_DISCIPLINE": "关联学科",
            "OFFERS": "开设专业",
            "INSTANCE_OF": "对应专业概念",
            "BELONGS_TO": "归属",
            "LOCATED_IN": "位于",
        }.items():
            text = text.replace(raw, label)
        return text
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        return text
    if not isinstance(value, dict):
        return text
    if field_path == "multi_hop_filter":
        parts = []
        prov = value.get("province_name") or ""
        city = value.get("city_name") or ""
        loc = city if (city and prov and city.startswith(prov)) else f"{prov}{city}"
        if loc:
            parts.append(f"地区：{loc}")
        if value.get("honor_tags"):
            parts.append("层次/标签：" + "、".join(value["honor_tags"]))
        if value.get("matched_majors"):
            parts.append("命中专业：" + "、".join(value["matched_majors"]))
        hs = value.get("historical_score")
        if isinstance(hs, dict):
            parts.append(
                f"历史{'专业' if hs.get('scope') == 'major' else '院校'}最低分：{hs.get('year')}年 "
                f"{hs.get('province_name') or ''}{hs.get('category') or ''}"
                f"（{hs.get('batch') or '批次未记录'}，{hs.get('enrollment_type') or '招生类型未记录'}）"
                f"{hs.get('score')}分 / 位次 {hs.get('rank') if hs.get('rank') is not None else '未记录'}"
            )
        return "；".join(parts) if parts else text
    if field_path == "graph_set_compare":
        lines = [
            f"共同关联学科（共{value.get('common_discipline_count', 0)}个）："
            + ("、".join(value.get("common_disciplines_sample") or []) or "暂无"),
            f"共同专业概念（共{value.get('common_major_count', 0)}个）："
            + ("、".join(value.get("common_majors_sample") or []) or "暂无"),
        ]
        for sname, info in (value.get("per_school") or {}).items():
            uniq_d = "、".join((info.get("unique_disciplines_sample") or [])[:5]) or "无独有记录"
            uniq_m = "、".join((info.get("unique_majors_sample") or [])[:5]) or "无独有记录"
            p = info.get("province") or ""
            c = info.get("city") or ""
            loc = c if (c and p and c.startswith(p)) else f"{p}{c}"
            lines.append(
                f"{sname}（{loc}，共{info.get('total_disciplines', 0)}学科/{info.get('total_majors', 0)}专业）：独有学科示例[{uniq_d}]；独有专业示例[{uniq_m}]"
            )
        return "；".join(lines)
    if field_path == "community_summary":
        parts = [value.get("scope") or "图谱汇总"]
        if "total_universities" in value:
            parts.append(f"高校总数：{value['total_universities']} 所")
        if value.get("honor_breakdown"):
            parts.append(
                "层次分布：" + "、".join(f"{x['tag']} {x['count']}所" for x in value["honor_breakdown"][:8])
            )
        if value.get("top_cities"):
            parts.append(
                "主要城市：" + "、".join(f"{x['city']}({x['count']}所)" for x in value["top_cities"][:6])
            )
        if value.get("top_disciplines"):
            parts.append(
                "高频学科：" + "、".join(f"{x['name']}({x['count']}校)" for x in value["top_disciplines"][:6])
            )
        if value.get("by_province"):
            parts.append(
                "各省分布前排："
                + "、".join(
                    f"{x['province']} {x['count']}所（如{'/'.join(x.get('samples') or [])}）"
                    for x in value["by_province"][:8]
                )
            )
        return "；".join(parts)
    if field_path == "fractional":
        return (
            f"{value.get('province_name')} {value.get('year')}年 {value.get('category')}（{value.get('degree')}）"
            f"分段 {value.get('score_band')}：本段人数 {value.get('same_score_count') if value.get('same_score_count') is not None else '未记录'}，"
            f"历史累计位次 {value.get('cumulative_rank') or '未记录'}（{value.get('notice')}）"
        )
    if field_path == "major_score":
        return (
            f"专业：{value.get('major_name')}；年份：{value.get('year')}；生源地：{value.get('province_name') or '未记录'}；"
            f"类别：{value.get('category')}；批次：{value.get('batch')}；"
            f"招生类型：{value.get('enrollment_type') or '未记录'}；"
            f"最低分：{value.get('score') if value.get('score') is not None else '未记录'}；"
            f"最低位次：{value.get('rank') if value.get('rank') is not None else '未记录'}"
        )
    if field_path == "lowScore":
        value = {**(filters or {}), **value}
        labels = {
            "year": "年份",
            "province_name": "生源地",
            "category": "考生类别",
            "batch": "批次",
            "enrollment_type": "招生类型",
            "score": "最低分",
            "rank": "最低位次",
            "low_score_raw": "原始值",
        }
        prefix = "历史院校录取对照；" if value.get("rank_window") else ""
        return prefix + "；".join(
            f"{label}：{value.get(key) if value.get(key) is not None else '未记录'}"
            for key, label in labels.items()
        )
    labels = {
        "province_name": "省份",
        "city_name": "城市",
        "address": "地址",
        "degree": "培养层次",
        "duration": "学制",
    }
    parts = [f"{label}：{value[key]}" for key, label in labels.items() if value.get(key)]
    return "；".join(parts) if parts else ("名称：" + str(value.get("name"))) if value.get("name") else text
