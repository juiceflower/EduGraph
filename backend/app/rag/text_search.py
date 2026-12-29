"""Hybrid text retrieval with explicit scope and a model-free lexical fallback."""

import asyncio
import math
import re

from app.rag.retrieval import record_channel, weighted_rrf

_QUERY_OPERATORS = re.compile(r"\b(?:AND|OR|NOT|TO)\b", re.IGNORECASE | re.ASCII)
_FIELD_AND_CONDITIONS = """
  AND (NOT $profile OR c.field_path IN ['intro','description'])
  AND ($year IS NULL OR c.year=$year) AND ($province_id IS NULL OR c.province_id=$province_id)
  AND ($category IS NULL OR c.category=$category) AND ($batch IS NULL OR c.batch=$batch)
  AND ($enrollment_type IS NULL OR c.enrollment_type=$enrollment_type)
"""
_INDEX_FILTER = """
  WHERE c.data_version=$version AND (size($ids)=0 OR c.entity_id IN $ids)
""" + _FIELD_AND_CONDITIONS
_SCOPED_MATCH = """
  MATCH (c:Evidence31) WHERE c.entity_id IN $ids AND c.data_version=$version
""" + _FIELD_AND_CONDITIONS


def lexical_terms(text: str) -> set[str]:
    terms = set(re.findall(r"[a-z0-9]{2,}", text.casefold()))
    terms.update(re.findall(r"(?=([\u3400-\u9fff]{2}))", text))
    return terms


def _ids(rows):
    return list(dict.fromkeys(row["item"]["chunk_id"] for row in rows))


async def search_text(service, query, route, plan, mode, scope, trace, user_scope):
    settings = service.s
    top = plan.candidates
    params = {
        "ids": scope,
        "version": settings.data_version,
        "q": " ".join(_QUERY_OPERATORS.sub(" ", re.sub(r"[^\w\u3400-\u9fff ]|_", " ", query)).split()),
        "top": top,
        "pool": min(160, 4 * top) if scope or route.filters else top,
        "profile": route.kind in ("semantic_qa", "comparison"),
        **{
            name: route.filters.get(name)
            for name in ("year", "province_id", "category", "batch", "enrollment_type")
        },
    }

    async def fulltext():
        if not params["q"]:
            return []
        return await service.repo._read(
            "CALL db.index.fulltext.queryNodes('evidence31_fulltext',$q,{limit:$pool}) "
            "YIELD node AS c,score " + _INDEX_FILTER
            + " RETURN c{.*,embedding:null} AS item,score ORDER BY score DESC,c.chunk_id LIMIT $top",
            params,
        )

    vector_path = "global_ann_postfilter"
    scope_overflow = False

    async def vector_search():
        nonlocal vector_path, scope_overflow
        vector = await service._query_vector(query, user_scope)
        if scope and plan.exact_scope:
            rows = await service.repo._read(
                _SCOPED_MATCH + " AND c.embedding IS NOT NULL RETURN c{.*} AS item ORDER BY c.chunk_id LIMIT 257",
                params,
            )
            if len(rows) <= 256:
                vector_path = "entity_exact_vector"
                if not rows:
                    return []

                def nearest():
                    import numpy as np

                    matrix = np.asarray([row["item"]["embedding"] for row in rows], dtype=np.float32)
                    scores = matrix @ np.asarray(vector, dtype=np.float32)
                    return [rows[int(i)] for i in np.argsort(-scores, kind="stable")[:top]]

                return await asyncio.to_thread(nearest)
            scope_overflow = True
        return await service.repo._read(
            "CALL db.index.vector.queryNodes('evidence31_vector',$pool,$vector) "
            "YIELD node AS c,score " + _INDEX_FILTER
            + " RETURN c{.*,embedding:null} AS item,score ORDER BY score DESC,c.chunk_id LIMIT $top",
            {**params, "vector": vector},
        )

    async def scoped_lexical(missing):
        masked = query
        for entity in route.entities:
            masked = masked.replace(entity["name"], " ")
        terms = lexical_terms(masked)
        if not terms:
            return []
        rows = await service.repo._read(
            _SCOPED_MATCH + " RETURN c{.*,embedding:null} AS item ORDER BY c.chunk_id LIMIT 257",
            {**params, "ids": missing},
        )
        if len(rows) > 256:
            return []
        scores = [(len(terms & lexical_terms(row["item"]["text"])), row) for row in rows]
        scores.sort(key=lambda pair: (-pair[0], pair[1]["item"]["chunk_id"]))
        return [row for score, row in scores if score > 0][:top]

    channels = service.retrieval_channels
    async with asyncio.TaskGroup() as tasks:
        dense_task = sparse_task = None
        if plan.vector_weight > 0:
            dense_task = tasks.create_task(channels.run("vector", vector_search, settings.rag_vector_timeout))
        if mode != "vector" and plan.lexical_weight > 0:
            sparse_task = tasks.create_task(channels.run("fulltext", fulltext, settings.rag_search_timeout))
    dense = []
    if dense_task:
        vector_rows, dense_report = dense_task.result()
        dense = vector_rows or []
        record_channel(trace, "vector", {**dense_report, "count": len(dense), "path": vector_path})
        if dense_report["status"] in ("ok", "empty"):
            trace["channels"].append(vector_path)
    if scope_overflow:
        trace["degraded_reasons"].append("entity_scope_over_256_fallback_ann")

    sparse, scoped = [], []
    if sparse_task:
        full, sparse_report = sparse_task.result()
        sparse = full or []
        record_channel(trace, "fulltext", {**sparse_report, "count": len(sparse)})
        if sparse_report["status"] in ("ok", "empty"):
            trace["channels"].append("fulltext")
        missing = [uid for uid in scope if not any(row["item"]["entity_id"] == uid for row in sparse)]
        if missing:
            rows, report = await channels.run(
                "scoped_lexical", lambda: scoped_lexical(missing), settings.rag_search_timeout
            )
            scoped = rows or []
            record_channel(trace, "scoped_lexical", {**report, "count": len(scoped)})
            if scoped:
                trace["channels"].append("scoped_lexical")

    # A scoped rescue is still one lexical vote. Reserve room when the global index found only one school.
    lexical = [row for pair in zip(sparse, scoped, strict=False) for row in pair]
    shared = min(len(sparse), len(scoped))
    lexical.extend(sparse[shared:] + scoped[shared:])
    rows_by_id = {row["item"]["chunk_id"]: row["item"] for row in lexical + dense}
    requested = {"lexical": plan.lexical_weight, "vector": plan.vector_weight}
    ranked, active, ranks = weighted_rrf(
        {"lexical": _ids(lexical), "vector": _ids(dense)}, requested, plan.rrf_k
    )
    fused = ranked[:top]
    trace.setdefault("fusion", []).append({
        "profile": plan.fusion_profile,
        "scope": scope,
        "requested_weights": requested,
        "active_weights": active,
        "ranks": {key: ranks[key] for key in fused[:8]},
    })
    prefix = "supplement_" if trace["supplement_count"] else ""
    trace["stages"].update({
        prefix + "fulltext_before_filter": _ids(sparse),
        prefix + "fulltext_after_filter": _ids(sparse + scoped),
        prefix + "vector_before_filter": _ids(dense),
        prefix + "vector_after_filter": _ids(dense),
        prefix + "pre_rerank": fused.copy(),
        prefix + "fusion": fused.copy(),
    })

    if fused and plan.rerank and mode != "vector":
        async def rerank():
            ranks = await service.models.rank(query, [rows_by_id[key]["text"] for key in fused])
            if (
                sorted(item["index"] for item in ranks) != list(range(len(fused)))
                or any(not math.isfinite(item["score"]) for item in ranks)
            ):
                raise ValueError("invalid reranker result")
            return [fused[item["index"]] for item in sorted(ranks, key=lambda item: -item["score"])]

        reranked, report = await channels.run("reranker", rerank, settings.rag_rerank_timeout)
        record_channel(trace, "reranker", report)
        trace["rerank_ms"] += report["elapsed_ms"]
        if reranked:
            fused = reranked
            trace["channels"].append("rerank")

    trace["stages"][prefix + "post_rerank"] = fused.copy()
    items = []
    for key in fused:
        try:
            item = service.evidence(rows_by_id[key])
        except (KeyError, ValueError):
            trace["degraded_reasons"].append("evidence_metadata_missing")
            continue
        if item.source_kind == "derived_entity":
            trace["degraded_reasons"].append("derived_entity_provenance")
        items.append(item)
    return items
