"""OpenViking-inspired L0 / L1 / L2 tiered context views for progressive Agentic GraphRAG loading.

- L0 (Abstract, ~40 tokens): entity card for fast planning & candidate pruning.
- L1 (Overview, ~200 tokens): structured profile, discipline/major coverage & score range summary.
- L2 (Details): raw verifiable Evidence31 chunks / source records loaded on demand for grounding.
"""

import hashlib
import json
from typing import Literal

from app.rag.contracts import Evidence
from app.rag.graph_ir import SubgraphAccumulator


def _stable_id(prefix: str, payload: dict) -> str:
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return f"{prefix}-{digest[:32]}"


async def load_tiered_context(
    repo,
    entity_id: str,
    level: Literal["L0", "L1", "L2"],
    data_version: str,
    query_hint: str = "",
) -> dict:
    """按 L0/L1/L2 三级按需加载高校或专业上下文，控制 Agent 窗口预算同时保留 L2 原始溯源。"""
    rows = await repo._read(
        "MATCH (e:Entity {entity_id: $id}) "
        "RETURN e{.entity_id,.name,.type,.province_name,.city_name,.honor_tags,.degree,.duration,"
        ".university_id,.source_record_id,.data_version} AS item, "
        "properties(e)['address'] AS address LIMIT 1",
        {"id": entity_id},
    )
    if not rows:
        return {"found": False, "level": level, "summary": None, "evidence": [], "subgraph": {}}

    ent = rows[0]["item"]
    address = rows[0].get("address")
    honors = [
        h
        for h in (ent.get("honor_tags") or [])
        if h in ("985工程", "211工程", "双一流", "公办", "民办", "普通本科", "专科（高职）", "理工类", "综合类", "师范类", "医药类", "财经类")
    ][:6]

    # L0: 极简身份卡片（低 Token，规划与筛选剪枝用）
    l0 = {
        "entity_id": ent["entity_id"],
        "name": ent["name"],
        "type": ent["type"],
        "province": ent.get("province_name"),
        "city": ent.get("city_name"),
        "honors": honors,
        "degree": ent.get("degree"),
    }
    graph = SubgraphAccumulator()
    graph.add_node(ent["entity_id"], ent["name"], ent["type"], role="seed")

    if level == "L0":
        ev = Evidence(
            evidence_id=f"fact-{ent['entity_id']}",
            entity_id=ent["entity_id"],
            entity_type=ent["type"],
            title=ent["name"],
            text=json.dumps({k: v for k, v in l0.items() if v}, ensure_ascii=False),
            source_record_id=ent.get("source_record_id") or f"{data_version}:l0:{ent['entity_id']}",
            field_path="properties",
            data_version=data_version,
            source_kind="structured",
        )
        return {"found": True, "level": "L0", "summary": l0, "evidence": [ev], "subgraph": graph.to_dict()}

    # L1: 结构化聚合画像（学科、专业覆盖、近3年录取范围 + 首段概览）
    if ent["type"] == "University":
        meta_rows = await repo._read(
            """
            MATCH (u:University {entity_id: $id})
            OPTIONAL MATCH (u)-[:HAS_DISCIPLINE]->(d:Discipline)
            WITH u, collect(DISTINCT d{.entity_id,.name,.type})[..12] AS disciplines
            OPTIONAL MATCH (u)-[:OFFERS]->(o:MajorOffering)
            WITH u, disciplines, count(DISTINCT o) AS offering_count, collect(DISTINCT o.name)[..10] AS sample_majors
            OPTIONAL MATCH (s:ScoreRecord {university_id: u.entity_id})
            WHERE s.score IS NOT NULL
            WITH disciplines, offering_count, sample_majors,
                 min(s.year) AS min_year, max(s.year) AS max_year, count(s) AS score_records
            RETURN disciplines, offering_count, sample_majors, min_year, max_year, score_records
            """,
            {"id": entity_id},
        )
        m = meta_rows[0] if meta_rows else {}
        for d in (m.get("disciplines") or [])[:8]:
            if d.get("entity_id"):
                graph.add_node(d["entity_id"], d["name"], d.get("type") or "Discipline", role="matched")
                graph.add_edge(entity_id, d["entity_id"], "HAS_DISCIPLINE")
        l1 = {
            **l0,
            "address": address,
            "discipline_count": len(m.get("disciplines") or []),
            "disciplines": [d["name"] for d in (m.get("disciplines") or []) if d.get("name")],
            "imported_offering_count": m.get("offering_count", 0),
            "sample_majors": m.get("sample_majors") or [],
            "score_coverage": {
                "records": m.get("score_records", 0),
                "years": [m.get("min_year"), m.get("max_year")] if m.get("min_year") else [],
            },
        }
    else:
        l1 = {**l0, "address": address}

    evidence: list[Evidence] = []
    if ent.get("source_record_id"):
        evidence.append(
            Evidence(
                evidence_id=_stable_id("l1", {"id": ent["entity_id"], "level": "L1"}),
                entity_id=ent["entity_id"],
                entity_type=ent["type"],
                title=f"{ent['name']}（L1 概览）",
                text=json.dumps(l1, ensure_ascii=False),
                source_record_id=ent["source_record_id"],
                field_path="properties",
                data_version=data_version,
                source_kind="structured",
            )
        )

    if level == "L1":
        return {"found": True, "level": "L1", "summary": l1, "evidence": evidence, "subgraph": graph.to_dict()}

    # L2: 钻取可追溯的原始 Evidence31 片段（按 query_hint 关键词优先排序）
    chunks = await repo._read(
        """
        MATCH (c:Evidence31 {entity_id: $id, data_version: $version})
        WHERE c.field_path IN ['intro', 'description'] AND c.source_record_id IS NOT NULL
        RETURN c{.*, embedding: null} AS item
        ORDER BY c.chunk_id LIMIT 12
        """,
        {"id": entity_id, "version": data_version},
    )
    if query_hint:
        import re

        terms = set(re.findall(r"[\u4e00-\u9fff]{2}", query_hint))
        chunks.sort(
            key=lambda r: (
                -sum(t in (r["item"].get("text") or "") for t in terms),
                r["item"]["chunk_id"],
            )
        )
    for row in chunks[:4]:
        item = row["item"]
        evidence.append(
            Evidence(
                evidence_id=item["chunk_id"],
                entity_id=item["entity_id"],
                entity_type=item["entity_type"],
                title=item.get("title") or ent["name"],
                text=item["text"],
                source_record_id=item["source_record_id"],
                field_path=item["field_path"],
                data_version=item["data_version"],
                source_url=item.get("source_url"),
                source_kind="text",
            )
        )
    return {
        "found": True,
        "level": "L2",
        "summary": {**l1, "l2_chunks_loaded": len(chunks[:4])},
        "evidence": evidence,
        "subgraph": graph.to_dict(),
    }
