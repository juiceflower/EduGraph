"""Replay frozen source-labelled queries, with optional one-variable retrieval ablations."""

import argparse
import asyncio
import hashlib
import json
import math
import re
import statistics
import sys
import unicodedata
from pathlib import Path

from fastapi import HTTPException
from neo4j.exceptions import DriverError, Neo4jError

ROOT = Path(__file__).resolve().parents[2]
SUITE = Path(__file__).with_name("benchmark.json")
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import get_settings  # noqa: E402
from app.core.errors import DependencyUnavailable  # noqa: E402
from app.db.resources import Resources  # noqa: E402
from app.rag.plan import STRATEGY_VERSION  # noqa: E402

ARMS = {
    "policy": {},
    "policy-no-rerank": {"rerank": False},
    "equal": {"lexical_weight": 0.5, "vector_weight": 0.5, "fusion_profile": "equal", "rerank": False},
    "lexical": {"lexical_weight": 1, "vector_weight": 0, "fusion_profile": "lexical", "rerank": False},
    "vector": {"lexical_weight": 0, "vector_weight": 1, "fusion_profile": "vector", "rerank": False},
}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def load_suite(path):
    benchmark = json.loads(path.read_text(encoding="utf-8"))
    if digest(benchmark) != path.with_suffix(".sha256").read_text(encoding="ascii").strip():
        raise ValueError("题集内容与冻结摘要不一致")
    splits = {}
    case_ids = set()
    for case in benchmark["cases"]:
        if case["id"] in case_ids:
            raise ValueError(f"重复题号 {case['id']}")
        case_ids.add(case["id"])
        for family in case["families"]:
            if splits.setdefault(family, case["split"]) != case["split"]:
                raise ValueError(f"实体或来源族跨开发集和留出集：{family}")
        for group in case.get("groups", []):
            if not group["alternatives"] or any(not alt["terms"] for alt in group["alternatives"]):
                raise ValueError(f"事实组缺少原文判据 {case['id']}")
    return benchmark


def normalize(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).casefold()


def contains(haystack, needles):
    haystack = normalize(haystack)
    return all(normalize(term) in haystack for term in needles)


def group_match(group, evidence, *, quote=None):
    return any(
        evidence["field_path"] == alt["field"]
        and ("source" not in alt or evidence["source_record_id"] == alt["source"])
        and ("title" not in alt or evidence["title"] == alt["title"])
        and contains(evidence["text"] if quote is None else quote, alt["terms"])
        for alt in group["alternatives"]
    )


def grade(case, result):
    groups = case.get("groups", [])
    route_ok = result["route"] in case["routes"]
    answer = result["answer"]
    evidence = result["evidence"]
    citations = set(result["citations"])
    grounding = result["retrieval_trace"].get("grounding", {})
    rows = {item["evidence_id"]: item for item in evidence}
    supported_quotes = []
    span_integrity = True
    for span in grounding.get("spans", []):
        item = rows.get(span["evidence_id"])
        start, end = span["start"], span["end"]
        if (
            item is None or span["evidence_id"] not in citations or not 0 <= start < end <= len(item["text"])
            or item["source_record_id"] != span["source_record_id"]
        ):
            span_integrity = False
            continue
        supported_quotes.append((item, item["text"][start:end]))

    def published(group):
        if grounding.get("method") == "source_spans":
            return any(group_match(group, item, quote=quote) for item, quote in supported_quotes)
        return any(item["evidence_id"] in citations and group_match(group, item) for item in evidence)

    ranks = [next((i for i, item in enumerate(evidence[:5], 1) if group_match(group, item)), None) for group in groups]
    grounded = [published(group) for group in groups]
    has_forbidden = any(contains(answer, [term]) for term in case.get("forbidden", []))
    reads_unavailable = any(
        code in result["degraded_reasons"] for code in ("required_path_unavailable", "text_channels_unavailable")
    )
    if groups:
        complete = all(grounded) and contains(answer, case.get("answer_terms", []))
    else:
        complete = not citations and not reads_unavailable
    relation = {
        "case_id": case["id"], "stratum": case["stratum"], "route": result["route"],
        "passed": route_ok and complete and not has_forbidden and span_integrity,
        "group_ranks_at_5": ranks, "supported_groups": grounded,
        "abstained": not citations, "answer": answer, "citation_ids": sorted(citations),
        "channel_runs": result["retrieval_trace"].get("channel_runs", []),
        "degraded_reasons": result["degraded_reasons"],
        "latency_ms": round(result["timings"]["total_ms"], 2),
    }
    if groups:
        relation.update(
            recall_at_5=sum(rank is not None for rank in ranks) / len(ranks),
            # Each atomic fact gets one vote even if several chunks repeat it.
            all_groups_at_5=all(rank is not None for rank in ranks),
            reciprocal_rank=max((1 / rank for rank in ranks if rank is not None), default=0),
        )
    return relation


def summarize(rows):
    positive = [row for row in rows if row.get("supported_groups")]
    negative = [row for row in rows if row.get("supported_groups") == []]
    latencies = sorted(row["latency_ms"] for row in rows if "latency_ms" in row)
    return {
        "cases": len(rows), "passed": sum(row["passed"] for row in rows),
        "positive_cases": len(positive), "negative_cases": len(negative),
        "negative_pass": sum(row["passed"] for row in negative),
        "mean_recall_at_5": statistics.mean(row["recall_at_5"] for row in positive) if positive else None,
        "all_groups_at_5": sum(row["all_groups_at_5"] for row in positive),
        "mean_reciprocal_rank": statistics.mean(row["reciprocal_rank"] for row in positive) if positive else None,
        "p95_ms": latencies[math.ceil(len(latencies) * 0.95) - 1] if latencies else None,
        "errors": sum("error_type" in row for row in rows),
    }


async def replay(args, suite):
    settings = get_settings().model_copy(update={
        "rag_cache_enabled": False, "rag_assist_router_enabled": False,
        "llm_base_url": get_settings().llm_base_url if args.with_selector else "",
    })
    if settings.data_version != suite["data_version"]:
        raise ValueError("配置的数据版本与题集不一致")
    resources = Resources(settings)
    try:
        rag = resources.rag
        if rag._corpus_version() != suite["corpus_sha256"]:
            raise ValueError("证据语料与验收题集冻结版本不一致")
        cases = [case for case in suite["cases"] if case["split"] == args.split]
        if args.ranking_slice:
            cases = [case for case in cases if case["stratum"] == "semantic"]
        if args.ranking_slice:
            # Warm the shared encoder before the first arm so a model load cannot skew the comparison.
            await rag.models.embed(["高校校史与专业信息"], query=True)
        reports = {}
        for arm in args.arm:
            rag.plan_overrides = ARMS[arm]
            rows = []
            for case in cases:
                try:
                    result = await rag.query(case["question"], "eval-reliability", use_memory=False)
                    rows.append(grade(case, result))
                except (DependencyUnavailable, DriverError, Neo4jError, HTTPException, TimeoutError) as exc:
                    rows.append({"case_id": case["id"], "stratum": case["stratum"], "passed": False,
                                 "error_type": type(exc).__name__})
            reports[arm] = {
                "summary": summarize(rows), "cases": rows,
                "by_stratum": {
                    name: summarize([row for row in rows if row["stratum"] == name])
                    for name in sorted({row["stratum"] for row in rows})
                },
            }
            print(arm, json.dumps(reports[arm]["summary"], ensure_ascii=False), flush=True)
        return {
            "suite_sha256": digest(suite), "data_version": suite["data_version"],
            "corpus_sha256": suite["corpus_sha256"], "strategy": STRATEGY_VERSION, "split": args.split,
            "selector": "configured" if args.with_selector else "local_excerpts", "reports": reports,
        }
    finally:
        await resources.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, default=SUITE)
    parser.add_argument("--split", choices=("development", "holdout"), default="holdout")
    parser.add_argument("--arm", choices=ARMS, nargs="+", default=["policy"])
    parser.add_argument("--ranking-slice", action="store_true")
    parser.add_argument("--with-selector", action="store_true", help="Use the configured LLM. May make billed calls.")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = asyncio.run(replay(args, load_suite(args.suite)))
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if any(arm["summary"]["errors"] for arm in report["reports"].values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
