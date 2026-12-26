# ruff: noqa: E402
"""仅构建派生库文本证据；固定模型/切片版本，逐批提交，未变更的向量不重复编码。"""

import argparse
import asyncio
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from neo4j import Query

from app.core.config import get_settings
from app.db.resources import Resources
from app.rag.contracts import stable_chunk_id, token_chunks
from app.rag.local import LocalModels


async def main(args):
    manifest = json.loads((ROOT / "data/manifests/phase3-models.json").read_text())
    settings = get_settings().model_copy(
        update={
            "rag_embedding_revision": manifest["embedding"]["revision"],
            "rag_reranker_revision": manifest["reranker"]["revision"],
        }
    )
    resources = Resources(settings)
    models = LocalModels(settings)
    started = time.perf_counter()
    counts = {
        "documents": 0,
        "chunks": 0,
        "encoded": 0,
        "skipped": 0,
        "failures": [],
        "tokens": [],
    }

    async def write(cypher, params=None):
        async with resources.graph.session(database=settings.neo4j_database) as session:
            result = await session.run(Query(cypher, timeout=60), params or {})
            return [r.data() async for r in result]

    try:
        await models.load()
        dimension = models.metadata["dimensions"]
        await write(
            "CREATE CONSTRAINT evidence_identity IF NOT EXISTS FOR (n:EvidenceChunk) REQUIRE n.chunk_id IS UNIQUE"
        )
        # 索引名固定，重新构建不同模型版本之前必须另建版本化索引，避免静默混入旧向量。
        existing = await write(
            "MATCH (c:EvidenceChunk) RETURN DISTINCT c.embedding_revision AS revision LIMIT 2"
        )
        if any(r["revision"] != settings.rag_embedding_revision for r in existing):
            raise RuntimeError("检测到不同模型向量版本，拒绝混入同一索引")
        completed = await write(
            "MATCH (c:EvidenceChunk) WHERE c.embedding_revision=$revision AND size(c.embedding)=$dimension RETURN c.chunk_id AS id LIMIT 100000",
            {"revision": settings.rag_embedding_revision, "dimension": dimension},
        )
        if len(completed) >= 100000:
            raise RuntimeError("超过本阶段元数据批次预算，请扩展为 keyset 分页")
        completed_ids = {row["id"] for row in completed}
        pending = []

        async def flush():
            if not pending:
                return
            vectors = await models.embed([item["text"] for item in pending])
            for item, vector in zip(pending, vectors, strict=True):
                item["embedding"] = vector
            await write(
                "UNWIND $rows AS row MATCH (e:Entity {entity_id:row.entity_id}) MERGE (c:EvidenceChunk {chunk_id:row.chunk_id}) SET c += row MERGE (e)-[:HAS_EVIDENCE]->(c)",
                {"rows": pending},
            )
            pending.clear()

        docs = []
        source = ROOT / "data/derived" / settings.data_version
        if args.limit == 200:
            for line in (source / "rag_documents.jsonl").open(encoding="utf8"):
                row = json.loads(line)
                docs.append(row)
        else:
            for line in (source / "entities.jsonl").open(encoding="utf8"):
                row = json.loads(line)
                # 输入格式见下方兼容处理，绝不读取原始百万级图谱。
                row = row.get("properties", row)
                if (
                    row.get("description")
                    and len(row["description"]) >= 40
                    and row.get("description_valid", True)
                ):
                    row["field_path"] = "intro" if row.get("type") == "University" else "description"
                    docs.append(row)
        docs = docs[: args.limit] if args.limit else docs
        # 公平基线的少量关系/数值文本保留原始来源映射，四组共享同一知识范围。
        facts_path = ROOT / "eval/baseline-facts.json"
        if facts_path.exists():
            docs.extend(json.loads(facts_path.read_text(encoding="utf8")))
        names = {
            json.loads(line)["entity_id"]: json.loads(line)["name"]
            for line in (source / "entities.jsonl").open(encoding="utf8")
        }
        for doc in docs:
            doc = doc.get("properties", doc)
            text = doc.get("text") or doc.get("description") or ""
            entity_id = doc.get("entity_id")
            if not entity_id or not text:
                continue
            title = names.get(entity_id, doc.get("name", doc.get("title", entity_id)))
            chunks = token_chunks(models.encoder.tokenizer, text, prefix=title + "：")
            counts["documents"] += 1
            for ordinal, chunk in enumerate(chunks):
                token_count = len(models.encoder.tokenizer.encode(chunk))
                # 同时使用 reranker tokenizer 检查预留 128 个 query token 的 pair 预算。
                if len(models.reranker.tokenizer.encode(chunk)) > 370:
                    counts["failures"].append(
                        {
                            "entity_id": entity_id,
                            "ordinal": ordinal,
                            "reason": "reranker_token_budget",
                        }
                    )
                    continue
                identifier = stable_chunk_id(
                    entity_id,
                    doc.get("field_path", "description"),
                    ordinal,
                    chunk,
                    settings.data_version,
                )
                if identifier in completed_ids:
                    counts["skipped"] += 1
                    continue
                item = {
                    "chunk_id": identifier,
                    "entity_id": entity_id,
                    "entity_type": doc.get("entity_type", doc.get("type", "University")),
                    "title": title,
                    "source_record_id": doc.get("source_record_id", entity_id),
                    "field_path": doc.get("field_path", "description"),
                    "ordinal": ordinal,
                    "data_version": settings.data_version,
                    "text": chunk,
                    "text_hash": hashlib.sha256(chunk.encode()).hexdigest(),
                    "embedding": None,
                    "embedding_model": "BAAI/bge-base-zh-v1.5",
                    "embedding_revision": settings.rag_embedding_revision,
                }
                pending.append(item)
                if len(pending) >= settings.rag_batch_size:
                    await flush()
                counts["encoded"] += 1
                counts["tokens"].append(token_count)
        await flush()
        await write(
            "CREATE FULLTEXT INDEX evidence_fulltext IF NOT EXISTS FOR (c:EvidenceChunk) ON EACH [c.text,c.title] OPTIONS {indexConfig: {`fulltext.analyzer`: 'cjk'}}"
        )
        await write(
            f"CREATE VECTOR INDEX evidence_vector IF NOT EXISTS FOR (c:EvidenceChunk) ON c.embedding OPTIONS {{indexConfig: {{`vector.dimensions`: {int(dimension)}, `vector.similarity_function`: 'cosine'}}}}"
        )
        await write("CREATE INDEX evidence_entity IF NOT EXISTS FOR (c:EvidenceChunk) ON (c.entity_id)")
        await write("CALL db.awaitIndexes(120)")
        counts["chunks"] = (await write("MATCH (c:EvidenceChunk) RETURN count(c) AS count"))[0]["count"]
        ids = await write("MATCH (c:EvidenceChunk) RETURN c.chunk_id AS id ORDER BY id LIMIT 100000")
        corpus = {
            "sha256": hashlib.sha256("".join(row["id"] for row in ids).encode()).hexdigest(),
            "chunks": len(ids),
            "data_version": settings.data_version,
        }
        corpus_path = ROOT / "data/manifests/phase3-corpus.json"
        temporary = corpus_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(corpus, indent=2), encoding="utf8")
        temporary.replace(corpus_path)
        counts["indexes"] = await write(
            "SHOW INDEXES YIELD name,state WHERE name STARTS WITH 'evidence_' RETURN name,state"
        )
        counts["elapsed_seconds"] = time.perf_counter() - started
        counts["model"] = manifest
        counts["runtime"] = models.metadata
        counts["query_instruction"] = "为这个句子生成表示以用于检索相关文章："
        (ROOT / "docs/evidence/phase3-kb.json").write_text(
            json.dumps(counts, ensure_ascii=False, indent=2), encoding="utf8"
        )
        print(json.dumps({k: v for k, v in counts.items() if k != "tokens"}, ensure_ascii=True))
    finally:
        await resources.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=200)
    asyncio.run(main(parser.parse_args()))
