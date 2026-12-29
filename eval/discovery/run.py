# ruff: noqa: E402
"""Read-only, source-labelled catalogue discovery A/B and reranking replay."""

import argparse
import asyncio
import hashlib
import json
import math
import re
import sqlite3
import statistics
import sys
from collections import defaultdict
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.core.config import get_settings
from app.db.resources import Resources
from app.rag.catalog_index import normalize

SUITE = Path(__file__).with_name("questions.json")
ARMS = ("v7", "lexical", "bge", "qwen")


def load_suite(path):
    suite = json.loads(path.read_text(encoding="utf-8"))
    digest = hashlib.sha256(json.dumps(suite, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    if digest != path.with_suffix(".sha256").read_text(encoding="ascii").strip():
        raise ValueError("Discovery suite freeze mismatch")
    families = defaultdict(set)
    identifiers = set()
    for row in suite["cases"]:
        if row["id"] in identifiers:
            raise ValueError("Duplicate case ID")
        identifiers.add(row["id"])
        families[row["family"]].add(row["split"])
    if any(len(splits) > 1 for splits in families.values()):
        raise ValueError("Discovery family in more than one split")
    return suite, digest


def contains_groups(terms, text):
    body = re.sub(r"\s+", "", normalize(text))
    return all(any(re.sub(r"\s+", "", normalize(term)) in body for term in group) for group in terms)


def within_scope(case, row):
    return (
        (not case.get("province") or row["province"] == case["province"])
        and (not case.get("degree") or row["degree"] == case["degree"])
        and (not case.get("school") or row["school"] == case["school"])
        and all(f"|{tag}|" in row["honors"] for tag in case.get("honors", []))
    )


def audit_sources(index, cases):
    """Validate labels against the full source rows, without running either retrieval policy."""
    with closing(sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        metadata = dict(conn.execute("SELECT key,value FROM metadata"))
        offerings = {row["id"]: dict(row) for row in conn.execute(
            "SELECT o.id,o.title,o.degree,s.title AS school,s.province,s.honors "
            "FROM offering o JOIN school s ON s.id=o.school_id"
        )}
        audits = {}
        for case in cases:
            if not case.get("majors"):
                continue
            placeholders = ",".join("?" for _ in case["majors"])
            records = conn.execute(
                "SELECT o.id,d.body FROM offering o JOIN binding b ON b.offering_id=o.id "
                f"JOIN document d ON d.id=b.document_id WHERE o.title IN ({placeholders})", case["majors"],
            )
            texts: dict[str, list[str]] = defaultdict(list)
            for row in records:
                if within_scope(case, offerings[row["id"]]):
                    texts[row["id"]].append(row["body"])
            valid = sum(contains_groups(case["terms"], " ".join(texts[uid])) for uid in texts)
            if not valid:
                raise ValueError(f"Positive case has no label supported by the pinned catalogue: {case['id']}")
            audits[case["id"]] = valid
    return metadata, offerings, audits


def grade(case, result, offerings):
    cited = set(result["citations"])
    trace = result["retrieval_trace"]
    published = [e for e in result["evidence"] if e["evidence_id"] in cited]
    items: dict[str, list[dict]] = {}
    for evidence in published:
        if evidence["entity_type"] == "MajorOffering":
            items.setdefault(evidence["entity_id"], []).append(evidence)
    ranked = list(items)[:3]
    matches = [
        uid for uid in ranked if uid in offerings and within_scope(case, offerings[uid])
        and offerings[uid]["title"] in case.get("majors", [])
        and contains_groups(case.get("terms", []), " ".join(e["text"] for e in items[uid]))
    ]
    wrong_scope = [uid for uid in ranked if uid not in offerings or not within_scope(case, offerings[uid])]
    complete = bool(matches) and not wrong_scope
    if not case.get("majors"):
        complete = not cited and "required_path_unavailable" not in result["degraded_reasons"]
    return {
        "case_id": case["id"], "track": case["track"], "positive": bool(case.get("majors")),
        "passed": complete, "route": result["route"], "ranked": [offerings.get(uid, {"id": uid}) for uid in ranked],
        "matched": matches, "reciprocal_rank": 1 / (ranked.index(matches[0]) + 1) if matches else 0.0,
        "judged_precision_at_3": len(matches) / max(len(ranked), 1), "wrong_scope": wrong_scope,
        "answer": result["answer"], "citations": sorted(cited), "channels": trace.get("channel_runs", []),
        "latency_ms": round(result["timings"]["total_ms"], 2),
    }


def audit_publication(index, result):
    if result["route"] != "program_discovery":
        return []
    errors = []
    published = set(result["citations"])
    with closing(sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        for item in result["evidence"]:
            if item["evidence_id"] not in published:
                continue
            row = conn.execute(
                "SELECT d.body,d.field,d.shared_schools,o.source_record,o.school_id "
                "FROM document d JOIN binding b ON b.document_id=d.id JOIN offering o ON o.id=b.offering_id "
                "WHERE d.id=? AND o.id=?",
                (item["document_id"], item["entity_id"]),
            ).fetchone()
            start, end = item["source_start"], item["source_end"]
            if (
                row is None or start is None or end is None or not 0 <= start < end <= len(row["body"])
                or item["text"] != row["body"][start:end]
                or item["source_record_id"] != row["source_record"] or item["field_path"] != row["field"]
                or not any(record["role"] == "school" and record["record_id"] == row["school_id"] for record in item["source_records"])
                or ((row["shared_schools"] > 1) != (item["source_scope"] == "shared"))
            ):
                errors.append(item["evidence_id"])
    return errors


def summarize(rows):
    positives = [row for row in rows if row["positive"]]
    negatives = [row for row in rows if not row["positive"]]
    durations = sorted(row["latency_ms"] for row in rows)
    return {
        "cases": len(rows), "passed": sum(row["passed"] for row in rows),
        "positive": len(positives), "hit_at_3": sum(bool(row["matched"]) for row in positives),
        "mrr_at_3": round(statistics.mean(row["reciprocal_rank"] for row in positives), 4) if positives else None,
        "judged_precision_at_3": round(statistics.mean(row["judged_precision_at_3"] for row in positives), 4) if positives else None,
        "negative": len(negatives), "correct_abstentions": sum(row["passed"] for row in negatives),
        "wrong_scope_cases": sum(bool(row["wrong_scope"]) for row in rows),
        "source_proof_failures": sum(bool(row["source_proof_errors"]) for row in rows),
        "p95_ms": durations[math.ceil(0.95 * len(durations)) - 1] if durations else None,
    }


async def replay(args):
    suite, digest = load_suite(args.suite)
    settings = get_settings().model_copy(update={"llm_base_url": "", "rag_cache_enabled": False, "rag_assist_router_enabled": False})
    cases = [case for case in suite["cases"] if case["split"] == args.split]
    meta, offerings, qrels = audit_sources(settings.rag_catalog_index, cases)
    if meta["revision"] != suite["catalog_revision"]:
        raise ValueError("Catalogue revision mismatch")
    output = {"suite_sha256": digest, "catalog_revision": meta["revision"], "split": args.split, "qrel_support_counts": qrels, "arms": {}}
    if args.audit_only:
        print(json.dumps(qrels, ensure_ascii=False))
        return output
    resources = Resources(settings)
    try:
        rag = resources.rag
        for arm in args.arm:
            rag.s = settings.model_copy(update={"rag_catalog_enabled": arm != "v7", "rag_catalog_ranker": arm if arm != "v7" else "lexical"})
            if arm == "v7":
                await rag.models.embed(["高校专业学习方向"], query=True)
                await rag.models.rank("高校专业学习方向", ["一条历史培养说明。"])
            elif arm == "bge":
                await rag.models.rank("高校专业学习方向", ["一条历史培养说明。"])
            elif arm == "qwen":
                await rag.catalog_ranker.rank("高校专业学习方向", ["一条历史培养说明。"])
            rows = []
            for case in cases:
                result = await rag.query(case["question"], "content-discovery-eval", use_memory=False)
                row = grade(case, result, offerings)
                row["source_proof_errors"] = audit_publication(settings.rag_catalog_index, result)
                if row["source_proof_errors"]:
                    row["passed"] = False
                rows.append(row)
            by_track = {track: summarize([row for row in rows if row["track"] == track]) for track in sorted({row["track"] for row in rows})}
            output["arms"][arm] = {"summary": summarize(rows), "by_track": by_track, "cases": rows}
            print(arm, json.dumps(output["arms"][arm]["summary"], ensure_ascii=False), flush=True)
        return output
    finally:
        await resources.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("development", "holdout"), default="holdout")
    parser.add_argument("--suite", type=Path, default=SUITE)
    parser.add_argument("--arm", choices=ARMS, nargs="+", default=["v7", "lexical"])
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--gate", choices=ARMS[1:], help="Compare this arm with V7 and fail on a quality regression.")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.gate and ("v7" not in args.arm or args.gate not in args.arm or args.audit_only):
        parser.error("--gate requires both v7 and the candidate in --arm")
    result = asyncio.run(replay(args))
    if args.gate:
        old = result["arms"]["v7"]["summary"]
        candidate = result["arms"][args.gate]["summary"]
        result["gate_passed"] = bool(
            candidate["hit_at_3"] > old["hit_at_3"]
            and candidate["correct_abstentions"] >= old["correct_abstentions"]
            and not candidate["wrong_scope_cases"]
            and not candidate["source_proof_failures"]
        )
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.gate and not result["gate_passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
