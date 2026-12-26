# ruff: noqa: E402 -- explicit local backend path bootstrap for offline CLI
"""Idempotent, bounded transactions into ONLY the independent derived graph."""

import argparse
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from neo4j import GraphDatabase, Query

from app.core.config import get_settings
from app.data.normalize import digest, read_jsonl
from app.db.graph_schema import IDENTITY_DDL

# These are authored templates, not user-supplied labels or Cypher.
ENTITY_QUERIES = {
    "University": "UNWIND $rows AS r MERGE (n:Entity:University {entity_id:r.entity_id}) SET n += r RETURN count(n) AS n",
    "Province": "UNWIND $rows AS r MERGE (n:Entity:Province {entity_id:r.entity_id}) SET n += r RETURN count(n) AS n",
    "City": "UNWIND $rows AS r MERGE (n:Entity:City {entity_id:r.entity_id}) SET n += r RETURN count(n) AS n",
    "MainDiscipline": "UNWIND $rows AS r MERGE (n:Entity:Discipline:MainDiscipline {entity_id:r.entity_id}) SET n += r RETURN count(n) AS n",
    "SubDiscipline": "UNWIND $rows AS r MERGE (n:Entity:Discipline:SubDiscipline {entity_id:r.entity_id}) SET n += r RETURN count(n) AS n",
    "MajorConcept": "UNWIND $rows AS r MERGE (n:Entity:MajorConcept {entity_id:r.entity_id}) SET n += r RETURN count(n) AS n",
    "MajorOffering": "UNWIND $rows AS r MERGE (n:Entity:MajorOffering {entity_id:r.entity_id}) SET n += r RETURN count(n) AS n",
}
REL_QUERIES = {
    "HAS_DISCIPLINE": "UNWIND $rows AS r MATCH (a:Entity {entity_id:r.source}),(b:Entity {entity_id:r.target}) MERGE (a)-[e:HAS_DISCIPLINE]->(b) SET e.provenance=r.provenance,e.data_version=r.data_version RETURN count(e) AS n",
    "LOCATED_IN": "UNWIND $rows AS r MATCH (a:Entity {entity_id:r.source}),(b:Entity {entity_id:r.target}) MERGE (a)-[e:LOCATED_IN]->(b) SET e.provenance=r.provenance,e.data_version=r.data_version RETURN count(e) AS n",
    "BELONGS_TO": "UNWIND $rows AS r MATCH (a:Entity {entity_id:r.source}),(b:Entity {entity_id:r.target}) MERGE (a)-[e:BELONGS_TO]->(b) SET e.provenance=r.provenance,e.data_version=r.data_version RETURN count(e) AS n",
    "OFFERS": "UNWIND $rows AS r MATCH (a:Entity {entity_id:r.source}),(b:Entity {entity_id:r.target}) MERGE (a)-[e:OFFERS]->(b) SET e.provenance=r.provenance,e.data_version=r.data_version RETURN count(e) AS n",
    "INSTANCE_OF": "UNWIND $rows AS r MATCH (a:Entity {entity_id:r.source}),(b:Entity {entity_id:r.target}) MERGE (a)-[e:INSTANCE_OF]->(b) SET e.provenance=r.provenance,e.data_version=r.data_version RETURN count(e) AS n",
}
SCORE_QUERY = """UNWIND $rows AS r
MERGE (n:ScoreRecord {record_id:r.record_id}) SET n += r
WITH n,r MATCH (u:Entity {entity_id:r.university_id}),(p:Entity {entity_id:r.province_id})
MERGE (u)-[:HAS_SCORE]->(n) MERGE (n)-[:FOR_PROVINCE]->(p) RETURN count(n) AS n"""
DOCUMENT_QUERY = """UNWIND $rows AS r
MERGE (n:RagDocument {document_id:r.document_id}) SET n += r
WITH n,r MATCH (u:Entity {entity_id:r.entity_id})
MERGE (u)-[:HAS_DOCUMENT]->(n) RETURN count(n) AS n"""


def run(args):
    s = get_settings()
    if urlsplit(s.neo4j_uri).port != 17687 or s.neo4j_database != "neo4j":
        raise ValueError("Importer is restricted to the local derived port 17687/database neo4j")
    folder = ROOT / "data/derived" / args.data_version
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    data = {}
    for name, meta in manifest["files"].items():
        path = folder / (name + ".jsonl")
        assert hashlib.sha256(path.read_bytes()).hexdigest() == meta["sha256"], "Derived file hash mismatch"
        data[name] = read_jsonl(path)
    ids = {row["entity_id"] for row in data["entities"]}
    assert len(ids) == len(data["entities"]), "Duplicate normalized entity identity"
    assert all(r["source"] in ids and r["target"] in ids for r in data["relationships"]), (
        "Unresolved relation"
    )
    run_id = args.data_version + ":" + digest(manifest)[:20]
    checkpoint = ROOT / ".runtime" / ("import-" + run_id.replace(":", "-") + ".json")
    checkpoint.parent.mkdir(exist_ok=True, parents=True)
    checkpoint_data = json.loads(checkpoint.read_text()) if args.resume and checkpoint.exists() else {}
    done = (
        set(checkpoint_data.get("completed_batches", []))
        if checkpoint_data.get("batch_size") == args.batch_size
        else set()
    )
    with GraphDatabase.driver(
        s.neo4j_uri,
        auth=(s.neo4j_user, s.neo4j_password.get_secret_value()),
        max_connection_pool_size=2,
    ) as driver:
        with driver.session(database=s.neo4j_database) as session:
            for ddl in IDENTITY_DDL:
                session.run(Query(ddl, timeout=30)).consume()
            session.run("CALL db.awaitIndexes(60)").consume()
            existing_run = session.run(
                "MATCH (r:ImportRun {run_id:$id}) RETURN r.run_id AS id", id=run_id
            ).single()
            if done and existing_run is None:
                # A local checkpoint must not skip data after a target rebuild.
                done.clear()
                print("No matching server import run; safely replaying idempotent batches.")
            session.run(
                "MERGE (r:ImportRun {run_id:$id}) SET r.data_version=$v,r.status='running'",
                id=run_id,
                v=args.data_version,
            ).consume()

            def batches(name, rows, query):
                for offset in range(0, len(rows), args.batch_size):
                    token = f"{name}:{offset}"
                    if token in done:
                        continue
                    batch = rows[offset : offset + args.batch_size]
                    result = session.run(Query(query, timeout=20), rows=batch)
                    n = result.single()["n"]
                    result.consume()
                    assert n == len(batch), "Import endpoint/type mismatch"
                    done.add(token)
                    tmp = checkpoint.with_suffix(".tmp")
                    tmp.write_text(
                        json.dumps(
                            {
                                "run_id": run_id,
                                "batch_size": args.batch_size,
                                "completed_batches": sorted(done),
                            }
                        ),
                        encoding="utf8",
                    )
                    tmp.replace(checkpoint)
                print(name, len(rows), flush=True)

            for kind, query in ENTITY_QUERIES.items():
                batches(kind, [e for e in data["entities"] if e["type"] == kind], query)
            for kind, query in REL_QUERIES.items():
                batches(kind, [r for r in data["relationships"] if r["kind"] == kind], query)
            batches("scores", data["scores"], SCORE_QUERY)
            batches("rag_documents", data["rag_documents"], DOCUMENT_QUERY)
            for statement, expected in (
                (
                    "MATCH (n:Entity {data_version:$v}) RETURN count(n) AS n",
                    len(data["entities"]),
                ),
                (
                    "MATCH (n:ScoreRecord {data_version:$v}) RETURN count(n) AS n",
                    len(data["scores"]),
                ),
                (
                    "MATCH (n:RagDocument {data_version:$v}) RETURN count(n) AS n",
                    len(data["rag_documents"]),
                ),
            ):
                actual = session.run(Query(statement, timeout=5), v=args.data_version).single()["n"]
                assert actual == expected, (
                    "Scoped import cardinality mismatch; inspect checkpoint before resuming"
                )
            session.run(
                "MATCH (r:ImportRun {run_id:$id}) SET r.status='completed',r.completed_at=$time",
                id=run_id,
                time=datetime.now(UTC).isoformat(),
            ).consume()
            counts = {
                "nodes": session.run("MATCH (n) RETURN count(n) AS n").single()["n"],
                "relationships": session.run("MATCH ()-[r]->() RETURN count(r) AS n").single()["n"],
            }
    evidence = ROOT / "docs/evidence"
    evidence.mkdir(exist_ok=True, parents=True)
    (evidence / args.result_file).write_text(
        json.dumps(
            {
                "run_id": run_id,
                "counts": counts,
                "batch_size": args.batch_size,
                "resume": args.resume,
                "data_version": args.data_version,
            },
            indent=2,
        ),
        encoding="utf8",
    )
    print(json.dumps(counts))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--data-version", default="legacy-20261207-v1")
    p.add_argument("--batch-size", type=int, choices=range(50, 501), default=250)
    p.add_argument("--resume", action="store_true")
    p.add_argument(
        "--result-file",
        choices=["import_first.json", "import_repeat.json", "import_resume.json"],
        default="import_first.json",
    )
    args = p.parse_args()
    if not __import__("re").fullmatch(r"[A-Za-z0-9_-]{1,64}", args.data_version):
        p.error("invalid version")
    run(args)
