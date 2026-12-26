# ruff: noqa: E402
"""向派生库幂等导入历史分数与一分一段；稳定内容ID、可恢复检查点，旧记录不覆盖。"""

import argparse
import collections
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from neo4j import GraphDatabase, Query

from app.core.config import get_settings
from app.data.normalize import canonical, digest, entity_id, integer_or_none, score_rank

VERSION = "admissions-20261214"


def run():
    settings = get_settings()
    folder = ROOT / "data/raw" / VERSION
    source = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    checkpoint = ROOT / ".runtime/admissions-import-checkpoint.json"
    replay = argparse.ArgumentParser(description=__doc__)
    replay.add_argument("--replay", action="store_true", help="重新执行全部 MERGE，验证幂等性而非跳过检查点")
    completed = (
        json.loads(checkpoint.read_text()) if checkpoint.exists() and not replay.parse_args().replay else {}
    )
    stats = {
        "revision": VERSION,
        "datasets": {},
        "created_nodes_this_run": 0,
        "created_relationships_this_run": 0,
    }
    with GraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_user, settings.neo4j_password.get_secret_value()),
        max_connection_pool_size=2,
    ) as driver:
        with driver.session(database=settings.neo4j_database) as session:
            universities = {
                str(r["legacy"]): r["id"]
                for r in session.run("MATCH (u:University) RETURN u.legacy_id AS legacy,u.entity_id AS id")
            }
            provinces = {
                str(r["legacy"]): r["id"]
                for r in session.run("MATCH (u:Province) RETURN u.legacy_id AS legacy,u.entity_id AS id")
            }
            offerings = {
                str(r["legacy"]): (r["id"], r["uid"])
                for r in session.run(
                    "MATCH (u:MajorOffering) RETURN u.legacy_id AS legacy,u.entity_id AS id,u.university_id AS uid"
                )
            }
            ddl = [
                "CREATE INDEX import_university_identity IF NOT EXISTS FOR (u:University) ON (u.entity_id)",
                "CREATE INDEX import_province_identity IF NOT EXISTS FOR (p:Province) ON (p.entity_id)",
                "CREATE INDEX import_offering_identity IF NOT EXISTS FOR (o:MajorOffering) ON (o.entity_id)",
                "CREATE CONSTRAINT fractional_identity IF NOT EXISTS FOR (t:FractionalTable) REQUIRE t.table_id IS UNIQUE",
                "CREATE INDEX fractional_conditions IF NOT EXISTS FOR (t:FractionalTable) ON (t.province_id,t.year,t.category,t.degree)",
                "CREATE CONSTRAINT major_score_identity IF NOT EXISTS FOR (s:MajorScoreRecord) REQUIRE s.record_id IS UNIQUE",
                "CREATE INDEX major_score_conditions IF NOT EXISTS FOR (s:MajorScoreRecord) ON (s.offering_id,s.province_id,s.year,s.category)",
                "CREATE INDEX major_score_school IF NOT EXISTS FOR (s:MajorScoreRecord) ON (s.university_id)",
                "CREATE INDEX major_score_offering IF NOT EXISTS FOR (s:MajorScoreRecord) ON (s.offering_id)",
                "CREATE INDEX school_score_school IF NOT EXISTS FOR (s:ScoreRecord) ON (s.university_id)",
                "CREATE INDEX school_score_page IF NOT EXISTS FOR (s:ScoreRecord) ON (s.university_id,s.province_id,s.category,s.batch)",
            ]
            for q in ddl:
                session.run(q).consume()
            session.run("CALL db.awaitIndexes(120)").consume()
            for label in ("fractional_line", "total_line", "major_line"):
                path = folder / (label + ".jsonl")
                if not path.exists():
                    continue
                # 清单哈希校验阻止中断/变更文件被误当同一导入版本。
                sha = hashlib.sha256()
                with path.open("rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        sha.update(block)
                assert sha.hexdigest() == source["datasets"][label]["sha256"]
                seen = set()
                pending = []
                rejected = collections.Counter()
                unique = 0
                raw = 0
                segment_count = 0
                started = time.perf_counter()

                def flush(line, pending=pending, label=label):
                    # 每200条一个事务，完成后才写检查点；重放时 MERGE + 唯一约束防重复。
                    # ON CREATE 保留此前阶段记录的原版本与来源，不覆盖已有内容。
                    if pending:
                        if label == "fractional_line":
                            q = "UNWIND $rows AS row MATCH (p:Province {entity_id:row.province_id}) MERGE (t:FractionalTable {table_id:row.table_id}) ON CREATE SET t += row MERGE (t)-[:FOR_PROVINCE]->(p)"
                        elif label == "total_line":
                            q = "UNWIND $rows AS row MATCH (u:University {entity_id:row.university_id}),(p:Province {entity_id:row.province_id}) MERGE (s:ScoreRecord {record_id:row.record_id}) ON CREATE SET s += row MERGE (u)-[:HAS_SCORE]->(s) MERGE (s)-[:FOR_PROVINCE]->(p)"
                        else:
                            q = "UNWIND $rows AS row MATCH (o:MajorOffering {entity_id:row.offering_id}),(p:Province {entity_id:row.province_id}) MERGE (s:MajorScoreRecord {record_id:row.record_id}) ON CREATE SET s += row MERGE (o)-[:HAS_MAJOR_SCORE]->(s) MERGE (s)-[:FOR_PROVINCE]->(p)"
                        res = session.run(Query(q, timeout=60), rows=pending)
                        summary = res.consume()
                        stats["created_nodes_this_run"] += summary.counters.nodes_created
                        stats["created_relationships_this_run"] += summary.counters.relationships_created
                        pending.clear()
                    completed[label] = line
                    temporary = checkpoint.with_suffix(".partial")
                    temporary.write_text(json.dumps(completed), encoding="utf8")
                    temporary.replace(checkpoint)

                with path.open(encoding="utf8") as stream:
                    for line_number, line in enumerate(stream, 1):
                        p = json.loads(line)
                        raw += 1
                        identity = digest(p)
                        if identity in seen:
                            continue
                        seen.add(identity)
                        pid = provinces.get(str(p.get("fk_province_id")))
                        year = integer_or_none(p.get("year"))
                        if not pid or year is None:
                            rejected["missing_province_or_year"] += 1
                            continue
                        if label == "fractional_line":
                            detail = json.loads(p["detail"])
                            assert isinstance(detail, dict)
                            segment_count += len(detail)
                            row = {
                                "table_id": entity_id("fractional_line", p["id"]),
                                "legacy_id": p["id"],
                                "province_id": pid,
                                "year": year,
                                "category": str(p.get("category") or ""),
                                "degree": str(p.get("degree") or ""),
                                "detail_json": p["detail"],
                                "source_record_id": f"{VERSION}:fractional_line:{p['id']}",
                                "row_count": len(detail),
                                "data_version": VERSION,
                            }
                        else:
                            uid = universities.get(str(p.get("fk_university_id")))
                            if label == "major_line":
                                offering = offerings.get(str(p.get("fk_major_id")))
                                if not offering:
                                    rejected["major_not_in_current_catalog"] += 1
                                    continue
                                uid = offering[1]
                            if not uid:
                                rejected["missing_university"] += 1
                                continue
                            if not p.get("branch") or not p.get("batch"):
                                rejected["missing_category_or_batch"] += 1
                                continue
                            row = {
                                "record_id": entity_id(label, identity),
                                "university_id": uid,
                                "province_id": pid,
                                "year": year,
                                "year_raw": str(p.get("year")),
                                "category": str(p["branch"]),
                                "batch": str(p["batch"]),
                                "enrollment_type": str(p.get("enrollmentType") or ""),
                                "low_score_raw": str(p.get("lowScore") or ""),
                                "control_score_raw": str(p.get("controlScore") or ""),
                                "raw_json": canonical(p),
                                "raw_sha256": identity,
                                "source_record_id": f"{VERSION}:{label}:{identity}",
                                "data_version": VERSION,
                                **score_rank(p.get("lowScore")),
                            }
                            if label == "major_line":
                                row["offering_id"] = offering[0]
                        unique += 1
                        if line_number <= completed.get(label, 0):
                            continue
                        pending.append(row)
                        if len(pending) >= 200:
                            flush(line_number)
                            if raw % 50000 < 200:
                                print(label, raw, flush=True)
                    flush(raw)
                stats["datasets"][label] = {
                    "raw_rows": raw,
                    "valid_unique_rows": unique,
                    "exact_duplicates": raw - len(seen),
                    "rejected": dict(rejected),
                    "score_segments": segment_count if label == "fractional_line" else None,
                    "elapsed_seconds": time.perf_counter() - started,
                }
                print(label, stats["datasets"][label], flush=True)
            session.run("CALL db.awaitIndexes(120)").consume()
            for label in ("ScoreRecord", "MajorScoreRecord", "FractionalTable"):
                stats[label] = session.run(f"MATCH (n:{label}) RETURN count(n) AS n").single()["n"]
            stats["score_universities"] = session.run(
                "MATCH (s:ScoreRecord) RETURN count(DISTINCT s.university_id) AS n"
            ).single()["n"]
    (ROOT / "data/manifests" / f"{VERSION}-import.json").write_text(
        json.dumps(stats, indent=2), encoding="utf8"
    )
    print(json.dumps(stats))


if __name__ == "__main__":
    run()
