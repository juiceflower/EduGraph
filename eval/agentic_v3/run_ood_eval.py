# ruff: noqa: E402
"""Reproducible first-run OOD evaluation for Agentic GraphRAG 3.0.

Measures:
  1. Experiment A: OOD semantic discovery A/B (FTS5 Lexical-Only vs FTS5 + BGE-768d + Qwen3-Reranker-0.6B)
  2. Experiment B: Real LLM Agentic GraphRAG multi-step orchestration + local Qwen3 NLI Claim Verification
  3. Experiment C: Bi-temporal Dual-Layer Memory superseding (615 -> 640) end-to-end with MySQL + Redis
"""

import asyncio
import json
import sys
import time
import uuid
from pathlib import Path

from sqlalchemy import delete

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import get_settings
from app.db.resources import Resources
from app.models import AppUser, UserMemoryFact
from app.rag.catalog_discovery import discover
from app.services.auth import hasher


def _hit_expected(matches: list[dict], keywords: list[str]) -> tuple[bool, bool]:
    if not matches:
        return False, False
    top1 = any(k in matches[0]["title"] for k in keywords)
    top3 = any(any(k in m["title"] for k in keywords) for m in matches[:3])
    return top1, top3


async def run_experiment_a(resources: Resources, data: dict) -> dict:
    rag = resources.rag
    rev = rag.catalog_index.revision()
    assert rev and rag.catalog_vectors.available_for(rev), "catalog-v8 and vectors must be built first"

    # Preload BGE encoder, FP16 vectors, and Qwen3-Reranker-0.6B for fair hot-path timing
    await rag.models.load_encoder()
    await asyncio.to_thread(rag.catalog_vectors._ensure_loaded, rev)
    await rag.catalog_ranker.warm()

    results = []
    lex_hits = lex_top1 = hyb_hits = hyb_top1 = 0

    for case in data["ood_discovery_cases"]:
        scope = {
            "schools": tuple(case["scope"]["schools"]),
            "province": case["scope"]["province"],
            "degree": case["scope"]["degree"],
            "honors": tuple(case["scope"]["honors"]),
        }
        req = {"revision": rev, "topics": [case["topic"]], "strict": False, "field": "", "scope": scope}

        # Baseline: Lexical-only (FTS5)
        rag.s = rag.s.model_copy(update={"rag_catalog_vector_enabled": False, "rag_catalog_ranker": "lexical"})
        t0 = time.perf_counter()
        t_lex = {"channels": [], "degraded_reasons": [], "channel_runs": [], "stages": {}}
        _, m_lex, _ = await discover(rag, req, t_lex, evidence_budget=6)
        lex_ms = round((time.perf_counter() - t0) * 1000, 1)
        l_top1, l_top3 = _hit_expected(m_lex, case["expected_title_keywords"])
        lex_top1 += int(l_top1)
        lex_hits += int(l_top3)

        # Upgraded: Hybrid (FTS5 + BGE-768d) + Qwen3-Reranker-0.6B
        rag.s = rag.s.model_copy(update={"rag_catalog_vector_enabled": True, "rag_catalog_ranker": "qwen"})
        t0 = time.perf_counter()
        t_hyb = {"channels": [], "degraded_reasons": [], "channel_runs": [], "stages": {}}
        _, m_hyb, _ = await discover(rag, req, t_hyb, evidence_budget=6)
        hyb_ms = round((time.perf_counter() - t0) * 1000, 1)
        h_top1, h_top3 = _hit_expected(m_hyb, case["expected_title_keywords"])
        hyb_top1 += int(h_top1)
        hyb_hits += int(h_top3)

        results.append(
            {
                "id": case["id"],
                "topic": case["topic"],
                "lexical_titles": [m["title"] for m in m_lex[:3]],
                "lexical_top1_hit": l_top1,
                "lexical_top3_hit": l_top3,
                "lexical_ms": lex_ms,
                "hybrid_titles": [m["title"] for m in m_hyb[:3]],
                "hybrid_top1_hit": h_top1,
                "hybrid_top3_hit": h_top3,
                "hybrid_channels": list(dict.fromkeys(t_hyb["channels"])),
                "hybrid_ms": hyb_ms,
            }
        )

    # Check negative OOD queries for false positive restraint
    negatives = []
    rag.s = rag.s.model_copy(update={"rag_catalog_vector_enabled": True, "rag_catalog_ranker": "qwen"})
    for neg in data["ood_negative_cases"]:
        req = {
            "revision": rev,
            "topics": [neg["topic"]],
            "strict": False,
            "field": "",
            "scope": {"schools": (), "province": "", "degree": "", "honors": ()},
        }
        t_neg = {"channels": [], "degraded_reasons": [], "channel_runs": [], "stages": {}}
        _, m_neg, _ = await discover(rag, req, t_neg, evidence_budget=6)
        negatives.append({"id": neg["id"], "topic": neg["topic"], "matched_count": len(m_neg), "titles": [m["title"] for m in m_neg]})

    n = len(data["ood_discovery_cases"])
    return {
        "total_positive_cases": n,
        "lexical_top1_rate": round(lex_top1 / n, 4),
        "lexical_top3_rate": round(lex_hits / n, 4),
        "hybrid_qwen_top1_rate": round(hyb_top1 / n, 4),
        "hybrid_qwen_top3_rate": round(hyb_hits / n, 4),
        "cases": results,
        "negative_restraint_cases": negatives,
    }


async def run_experiment_b_and_c(resources: Resources, data: dict) -> dict:
    rag = resources.rag
    rag.s = rag.s.model_copy(
        update={
            "rag_cache_enabled": False,
            "rag_catalog_vector_enabled": True,
            "rag_catalog_ranker": "qwen",
            "rag_agentic_enabled": True,
        }
    )

    e2e_results = []
    for case in data["agentic_e2e_cases"]:
        t0 = time.perf_counter()
        res = await rag.query(
            case["query"],
            f"eval-{case['id']}",
            use_memory=False,
            answer_mode=case["answer_mode"],
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        agent_trace = res["retrieval_trace"].get("agent_trace") or []
        tools_used = [s["tool"] for s in agent_trace if s.get("tool")]
        grounding = res["retrieval_trace"].get("grounding") or {}
        e2e_results.append(
            {
                "id": case["id"],
                "category": case["category"],
                "route": res["route"],
                "tools_used": tools_used,
                "citations_count": len(res["citations"]),
                "evidence_count": len(res["evidence"]),
                "subgraph_nodes": len((res["retrieval_trace"].get("subgraph") or {}).get("nodes") or []),
                "grounding": {
                    "method": grounding.get("method"),
                    "verifier": grounding.get("verifier"),
                    "checked_claims": grounding.get("checked_claims"),
                    "supported_claims": grounding.get("supported_claims"),
                    "weak_claims": grounding.get("weak_claims"),
                    "unsupported_claims": grounding.get("unsupported_claims"),
                    "support_ratio": grounding.get("support_ratio"),
                    "repaired": grounding.get("repaired"),
                },
                "degraded_reasons": res["degraded_reasons"],
                "usage": res["usage"],
                "elapsed_ms": elapsed_ms,
                "answer_preview": res["answer"][:260],
            }
        )

    # Experiment C: Bi-Temporal Dual-Layer Memory end-to-end with a temporary MySQL user
    uname = f"eval-mem-{uuid.uuid4().hex[:10]}"
    async with resources.sessions.begin() as db:
        u = AppUser(username=uname, email=f"{uname}@eval.local", password_hash=hasher.hash("Eval-Pass-12345"))
        db.add(u)
        await db.flush()
        eval_uid = int(u.id)

    conv_id = uuid.uuid4()
    try:
        scen = data["bitemporal_memory_scenario"]
        r1 = await rag.query(scen["turn1"], eval_uid, conversation_id=conv_id, use_memory=True, answer_mode="agentic")
        r2 = await rag.query(scen["turn2"], eval_uid, conversation_id=conv_id, use_memory=True, answer_mode="auto")
        active_facts = await rag.long_term_memory.list_facts(eval_uid, include_superseded=False)
        all_facts = await rag.long_term_memory.list_facts(eval_uid, include_superseded=True)
        superseded_scores = [f for f in all_facts if f["fact_key"] == "score_target" and f["status"] == "superseded"]
        active_scores = [f for f in active_facts if f["fact_key"] == "score_target"]

        memory_result = {
            "turn1_route": r1["route"],
            "turn1_tools": [s["tool"] for s in (r1["retrieval_trace"].get("agent_trace") or []) if s.get("tool")],
            "turn1_updated_facts": [f"{f['fact_key']}={f['fact_value']}" for f in r1["retrieval_trace"]["memory"]["long_term_updated"]],
            "turn1_grounding": r1["retrieval_trace"].get("grounding", {}).get("support_ratio"),
            "turn2_route": r2["route"],
            "turn2_tools": [s["tool"] for s in (r2["retrieval_trace"].get("agent_trace") or []) if s.get("tool")],
            "turn2_applied_facts": [f"{f['fact_key']}={f['fact_value']}" for f in r2["retrieval_trace"]["memory"]["long_term_applied"]],
            "turn2_grounding": r2["retrieval_trace"].get("grounding", {}).get("support_ratio"),
            "turn2_answer_preview": r2["answer"][:260],
            "active_score_after_turn2": active_scores[0]["fact_value"] if active_scores else None,
            "superseded_score_preserved": [f["fact_value"] for f in superseded_scores],
            "total_active_facts": len(active_facts),
            "total_history_rows": len(all_facts),
        }
    finally:
        await rag.memory.clear(eval_uid, conv_id)
        async with resources.sessions.begin() as db:
            await db.execute(delete(UserMemoryFact).where(UserMemoryFact.user_id == eval_uid))
            await db.execute(delete(AppUser).where(AppUser.id == eval_uid))

    return {"agentic_e2e": e2e_results, "bitemporal_memory": memory_result}


async def main():
    settings = get_settings()
    data = json.loads((ROOT / "eval/agentic_v3/ood_questions.json").read_text(encoding="utf-8"))
    resources = Resources(settings)
    try:
        exp_a = await run_experiment_a(resources, data)
        exp_bc = await run_experiment_b_and_c(resources, data)
    finally:
        await resources.close()

    report = {
        "schema": "agentic-v3-ood-eval-report",
        "model": settings.llm_model,
        "data_version": settings.data_version,
        "experiment_a_ood_discovery": exp_a,
        "experiment_b_agentic_e2e": exp_bc["agentic_e2e"],
        "experiment_c_bitemporal_memory": exp_bc["bitemporal_memory"],
    }
    out = ROOT / ".runtime/agentic-v3-ood-eval.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("=== EXPERIMENT A: OOD SEMANTIC DISCOVERY A/B ===")
    print(f"FTS5 Lexical-Only : Top-1 = {exp_a['lexical_top1_rate']*100:.1f}%, Top-3 = {exp_a['lexical_top3_rate']*100:.1f}%")
    print(f"Hybrid+BGE+Qwen3  : Top-1 = {exp_a['hybrid_qwen_top1_rate']*100:.1f}%, Top-3 = {exp_a['hybrid_qwen_top3_rate']*100:.1f}%")
    for c in exp_a["cases"]:
        print(f"  {c['id']} {c['topic']:12s} | Lex={c['lexical_titles'][:2]} | Hyb+Qwen3={c['hybrid_titles'][:2]}")
    print("Negatives:", [(n["topic"], n["matched_count"]) for n in exp_a["negative_restraint_cases"]])

    print("\n=== EXPERIMENT B: AGENTIC GRAPHRAG + QWEN3 NLI VERIFICATION ===")
    for r in exp_bc["agentic_e2e"]:
        g = r["grounding"]
        print(
            f"  {r['id']} ({r['category']}) route={r['route']} tools={r['tools_used']} "
            f"verifier={g['verifier']} claims={g['supported_claims']}/{g['checked_claims']} "
            f"repaired={g['repaired']} ms={r['elapsed_ms']}"
        )

    print("\n=== EXPERIMENT C: BI-TEMPORAL DUAL-LAYER MEMORY ===")
    m = exp_bc["bitemporal_memory"]
    print(
        f"  T1 route={m['turn1_route']} updated={m['turn1_updated_facts']} | "
        f"T2 route={m['turn2_route']} tools={m['turn2_tools']} active_score={m['active_score_after_turn2']} "
        f"superseded={m['superseded_score_preserved']} grounding={m['turn2_grounding']}"
    )
    print(f"\nFull report saved to {out}")


if __name__ == "__main__":
    asyncio.run(main())
