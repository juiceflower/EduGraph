# ruff: noqa: E402
"""仅新增专业目录与关系；不覆盖原节点、旧导出、向量或正式评测快照。"""

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.core.config import get_settings
from app.db.resources import Resources

VERSION = "catalog-20261214"


async def main():
    r = Resources(get_settings())
    try:
        folder = ROOT / "data/derived" / VERSION
        entities = [json.loads(line) for line in (folder / "entities.jsonl").open(encoding="utf8")]
        result = {"catalog_revision": VERSION, "created_nodes": 0, "created_relationships": 0}

        async def write(q, rows):
            async with r.graph.session(database=r.settings.neo4j_database) as session:
                res = await session.run(q, {"rows": rows})
                summary = await res.consume()
                result["created_nodes"] += summary.counters.nodes_created
                result["created_relationships"] += summary.counters.relationships_created

        for kind in ("MajorOffering", "MajorConcept"):
            rows = []
            for item in entities:
                p = item.get("properties", item)
                if p.get("type") != kind:
                    continue
                if not p.get("source_record_id"):
                    p["source_record_id"] = f"{VERSION}:derived_concept:{p['entity_id']}"
                p["catalog_revision"] = VERSION
                rows.append(p)
            # 标签仅来自程序固定枚举。ON CREATE避免原资料和已评测节点被覆盖。
            for start in range(0, len(rows), 200):
                await write(
                    f'MERGE (dummy:CatalogImportMarker {{version:"{VERSION}"}}) WITH dummy UNWIND $rows AS row MERGE (n:Entity {{entity_id:row.entity_id}}) ON CREATE SET n += row SET n:{kind}',
                    rows[start : start + 200],
                )
        relations = [json.loads(line) for line in (folder / "relationships.jsonl").open(encoding="utf8")]
        for kind in ("OFFERS", "INSTANCE_OF", "BELONGS_TO"):
            rows = [e for e in relations if e["kind"] == kind]
            for start in range(0, len(rows), 300):
                await write(
                    f"UNWIND $rows AS row MATCH (a:Entity {{entity_id:row.source}}),(b:Entity {{entity_id:row.target}}) MERGE (a)-[r:{kind}]->(b) ON CREATE SET r.provenance=row.provenance,r.data_version=row.data_version",
                    rows[start : start + 300],
                )
        rows = await r.rag.repo._read(
            "MATCH (m:Entity) WHERE m:MajorConcept OR m:MajorOffering RETURN m.type AS type,count(m) AS count",
            {},
        )
        result["counts"] = rows
        result["university_coverage"] = await r.rag.repo._read(
            "MATCH (m:MajorOffering) RETURN count(DISTINCT m.university_id) AS count", {}
        )
        result["source_read_only"] = True
        (ROOT / "data/manifests/catalog-extension-20261214.json").write_text(
            json.dumps(result, indent=2), encoding="utf8"
        )
        print(json.dumps(result))
    finally:
        await r.close()


asyncio.run(main())
