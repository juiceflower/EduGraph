"""Fault injection, source publication, and scoped memory regressions."""

import asyncio
import json
import threading
from uuid import uuid4

import pytest
from pydantic import SecretStr

from app.core.metrics import Metrics
from app.providers.models import HTTPModelProvider
from app.rag.contracts import Evidence, Route
from app.rag.graph_ir import GraphQueryIR, GraphReasoningEngine, parse_graph_ir
from app.rag.local import LocalModels
from app.rag.retrieval import RetrievalChannels, weighted_rrf
from app.rag.rewrite import EntityRef, HistoryTurn, rewrite_with_history
from app.rag.school_location import historical_subject, plain_location
from app.rag.source_spans import span_candidates

SCHOOL = {"type": "University", "entity_id": "school-a", "name": "青岚学院"}


def source(version):
    return Evidence(
        evidence_id="e-intro", entity_id=SCHOOL["entity_id"], entity_type="University",
        title=SCHOOL["name"], text="青岚学院：学校创办于1989年。学校以海岸生态教育为办学特色。学校从未开设医学专业。",
        source_record_id="catalog-a", field_path="intro", data_version=version,
    )


def as_row(item):
    return {"item": {**item.model_dump(), "chunk_id": item.evidence_id}}


def configure(service, *, llm=False):
    service.s = service.s.model_copy(update={
        "rag_cache_enabled": False,
        "llm_base_url": "https://unit.invalid" if llm else "",
        "llm_model": "unit",
        "llm_api_key": SecretStr("unit-only"),
    })
    service.plan_overrides.update(ppr_subgraph=False, facet_supplement=False, supplement=False, rerank=False)


def test_rrf_weights_are_relative_and_recovery_does_not_double_vote():
    channels = {"lexical": ["a", "a", "b"], "vector": ["c", "b"]}
    ranked, weights, ranks = weighted_rrf(channels, {"lexical": 0.7, "vector": 0.3}, 60)
    assert ranked == ["b", "a", "c"] and weights == {"lexical": 0.7, "vector": 0.3}
    assert ranks["b"] == {"lexical": 2, "vector": 2}
    ranked, weights, _ = weighted_rrf({**channels, "vector": []}, weights, 60)
    assert ranked == ["a", "b"] and weights == {"lexical": 1.0}


async def test_breaker_treats_empty_as_success_and_runs_one_recovery_probe():
    channels = RetrievalChannels(Metrics(), failure_limit=1, cooldown=0.01)

    async def fail():
        raise RuntimeError("fault injection")

    assert (await channels.run("vector", fail, 1))[1]["status"] == "error"
    assert (await channels.run("vector", fail, 1))[1]["status"] == "circuit_open"
    await asyncio.sleep(0.02)
    entered, finish = asyncio.Event(), asyncio.Event()

    async def lookup():
        entered.set()
        await finish.wait()
        return []

    probe = asyncio.create_task(channels.run("vector", lookup, 1))
    await asyncio.wait_for(entered.wait(), 1)
    assert (await channels.run("vector", fail, 1))[1]["status"] == "circuit_open"
    finish.set()
    assert (await probe)[1]["status"] == "empty"
    assert (await channels.run("vector", lookup, 1))[1]["status"] == "empty"


async def test_timeout_returns_while_local_thread_still_holds_its_slot():
    models = LocalModels(None)
    entered, release = threading.Event(), threading.Event()

    def infer():
        entered.set()
        release.wait(timeout=2)

    first = asyncio.create_task(models._thread(infer))
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        assert models.gate.locked()
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.02):
                await models._thread(lambda: pytest.fail("second inference started before the first ended"))
    finally:
        release.set()
        await asyncio.wait_for(models.close(), 1)


@pytest.mark.parametrize("break_vector,break_fulltext", [(True, False), (False, True), (True, True)])
async def test_text_failover_runs_sparse_and_dense_independently(resources, monkeypatch, break_vector, break_fulltext):
    service = resources.rag
    configure(service)
    item = source(service.s.data_version)
    started_embedding, started_fulltext = asyncio.Event(), asyncio.Event()

    async def vector(*args):
        started_embedding.set()
        await asyncio.wait_for(started_fulltext.wait(), 1)
        if break_vector:
            raise RuntimeError("encoder unavailable")
        return [1.0]

    async def read(cypher, params):
        assert params["version"] == service.s.data_version
        if "queryNodes('evidence31_fulltext'" in cypher:
            started_fulltext.set()
            await asyncio.wait_for(started_embedding.wait(), 1)
            if break_fulltext:
                raise RuntimeError("fulltext unavailable")
        elif "queryNodes('evidence31_vector'" not in cypher:
            pytest.fail("unexpected database call")
        return [as_row(item)]

    monkeypatch.setattr(service, "_query_vector", vector)
    monkeypatch.setattr(service.repo, "_read", read)
    evidence, trace = await service.retrieve("办学特色", Route(kind="semantic_qa"))
    reports = {row["channel"]: row["status"] for row in trace["channel_runs"]}
    assert reports["vector"] == ("error" if break_vector else "ok")
    assert reports["fulltext"] == ("error" if break_fulltext else "ok")
    if break_vector and break_fulltext:
        assert not evidence and "text_channels_unavailable" in trace["degraded_reasons"]
    else:
        assert evidence == [item]
        assert trace["fusion"][0]["active_weights"] == {"lexical" if break_vector else "vector": 1.0}


async def test_reranker_failure_preserves_fusion_order(resources, monkeypatch):
    service = resources.rag
    configure(service)
    service.plan_overrides.update(lexical_weight=1, vector_weight=0, rerank=True)
    initial = source(service.s.data_version)
    second = initial.model_copy(update={"evidence_id": "another-source", "source_record_id": "catalog-b"})

    async def read(*args):
        return [as_row(initial), as_row(second)]

    async def rank(*args):
        raise RuntimeError("reranker unavailable")

    monkeypatch.setattr(service.repo, "_read", read)
    monkeypatch.setattr(service.models, "rank", rank)
    selected, trace = await service.retrieve("青岚学院简介", Route(kind="semantic_qa"))
    assert selected == [initial, second]
    assert trace["stages"]["pre_rerank"] == trace["stages"]["post_rerank"]
    assert "reranker:error" in trace["degraded_reasons"]


@pytest.mark.parametrize("mode", ["invented_text", "unknown_span", "valid_span"])
async def test_sse_publishes_only_exact_selected_source_and_matches_json(resources, monkeypatch, mode):
    service = resources.rag
    configure(service, llm=True)
    item = source(service.s.data_version)

    async def route(_):
        return Route(kind="semantic_qa", entities=[SCHOOL])

    async def retrieve(*args, **kwargs):
        return [item], {"channels": ["fulltext"], "degraded_reasons": []}

    async def select(*args):
        selections = {"invented_text": "青岚学院开设医学专业 [e-intro]", "unknown_span": '{"spans":["S99"]}',
                      "valid_span": '{"spans":["S1"]}'}
        return {"choices": [{"message": {"content": selections[mode]}, "finish_reason": "stop"}]}

    monkeypatch.setattr(service, "route", route)
    monkeypatch.setattr(service, "retrieve", retrieve)
    monkeypatch.setattr(HTTPModelProvider, "generate", select)
    query = "青岚学院有没有开设医学专业？"
    result = await service.query(query, 1)
    frames = [frame async for frame in service.query_stream(query, 1)]
    assert not service.active_users
    assert frames[-2]["data"]["text"] == frames[-1]["data"]["answer"] == result["answer"]
    assert "青岚学院开设医学专业" not in json.dumps(frames, ensure_ascii=False)
    if mode == "valid_span":
        assert result["citations"] == [item.evidence_id]
        quote, = result["retrieval_trace"]["grounding"]["spans"]
        assert item.text[quote["start"]:quote["end"]] == "学校从未开设医学专业。"
    else:
        assert not result["citations"] and "invalid_citation" in result["degraded_reasons"]


def test_source_candidates_preserve_temporal_condition():
    assert not span_candidates("2001年青岚学院的办学特色", [source("v1")])


def test_location_routing_does_not_use_present_location_for_a_year_or_an_old_campus():
    assert not plain_location("青岚学院在哪一年建校？")
    assert not plain_location("青岚学院最初在哪个城市办学？")
    assert plain_location("青岚学院现在在哪个城市？")
    assert historical_subject("校史里出现的‘青岚学院红山分校’，对应现校是哪所、在哪座城市？") == "青岚学院红山分校"


def test_new_composition_preserves_province_honor_and_offering_and_rejects_ambiguous_regions():
    entities = [
        {"entity_id": "coast", "name": "山东", "type": "Province"},
        {"entity_id": "harbour", "name": "福建", "type": "Province"},
        {"entity_id": "m", "name": "港口航道与海岸工程", "type": "MajorConcept"},
    ]
    exact = parse_graph_ir("山东有哪些211高校开设港口航道与海岸工程专业？", [entities[0], entities[2]])
    assert exact and not exact.missing_conditions()
    assert (exact.province_id, exact.honors, exact.major_concept_id) == ("coast", ["211工程"], "m")
    ambiguous = parse_graph_ir("山东或福建有哪些211高校开设港口航道与海岸工程专业？", entities)
    assert ambiguous and "院校所在地与生源省份的对应关系" in ambiguous.missing_conditions()


async def test_missing_compare_entity_cannot_produce_intersection_of_subset():
    class Repo:
        async def _read(self, query, params):
            return [{"entity_id": "a"}, {"entity_id": "b"}]

    engine = GraphReasoningEngine(Repo(), "v1")
    ir = GraphQueryIR(operation="set_compare", university_ids=["a", "b", "missing"])
    evidence, _, meta = await engine.execute_ir(ir)
    assert not evidence and meta["missing_entity_ids"] == ["missing"]


async def test_fractional_first_hop_survives_unavailable_linkage_and_preserves_scope():
    class Repo:
        async def _read(self, query, params):
            if "FractionalTable" in query:
                return [{"province_name": "甲省", "item": {
                    "table_id": "v1-table", "year": 2021, "degree": "本科", "category": "物理类",
                    "source_record_id": "band-source", "detail_json": '{"600":{"num":20,"total":2900}}',
                }}]
            assert params["degree"] == "本科" and params["category"] == "物理类" and params["pid"] == "p1"
            raise RuntimeError("admissions path unavailable")

    engine = GraphReasoningEngine(Repo(), "v1", RetrievalChannels(Metrics(), failure_limit=1, cooldown=1))
    ir = GraphQueryIR(operation="fractional_linkage", year=2021, score_province_id="p1", degree="本科",
                      category="物理类", score_exact=600, rank_linkage=True)
    evidence, _, meta = await engine.execute_ir(ir)
    assert [item.field_path for item in evidence] == ["fractional"]
    assert meta["hops"][0]["status"] == "matched" and meta["hops"][1]["status"] == "unavailable"
    assert "暂时不可用" in meta["message"] and meta["cumulative_rank"] == 2900


def test_typed_major_score_keeps_batch_enrollment_and_explicit_threshold():
    entities = [SCHOOL, {"type": "MajorConcept", "name": "电子工程", "entity_id": "m"},
                {"type": "Province", "name": "天津", "entity_id": "p"}]
    ir = parse_graph_ir("青岚学院电子工程专业2021年天津物理类本科批A段招生类型：中外合作办学，最低分600分以上。", entities)
    assert ir is not None and not ir.missing_conditions()
    assert (ir.batch, ir.enrollment_type, ir.score_min) == ("本科批A段", "中外合作办学", 600)


def test_memory_does_not_cross_turns_or_guess_singular_from_two_entities():
    a, b = (EntityRef(entity_id=uid, name=name) for uid, name in [("a", "青岚学院"), ("b", "松浦学院")])
    first = HistoryTurn(query="问甲", entities=[a])
    second = HistoryTurn(query="问乙", entities=[b])
    assert not rewrite_with_history("前者在哪？", [first, second])[2]
    pair = HistoryTurn(query="比较甲乙", entities=[a, b])
    assert not rewrite_with_history("它在哪？", [pair])[2]
    assert rewrite_with_history("后者在哪？", [pair])[0] == "松浦学院在哪？"


@pytest.mark.integration
async def test_redis_memory_is_scoped_ttl_bound_and_clear_blocks_stale_writes(resources):
    memory = resources.rag.memory
    conversation_id = uuid4()
    version = resources.settings.data_version
    assert await memory.save(101, conversation_id, version, [SCHOOL])
    assert (await memory.load(101, conversation_id, version))[0].name == SCHOOL["name"]
    assert await memory.load(102, conversation_id, version) == []
    assert await memory.load(101, uuid4(), version) == []
    assert await memory.load(101, conversation_id, "next-version") == []
    key = memory.store.key("focus", memory.identifier(101, conversation_id))
    assert 0 < await resources.redis.ttl(key) <= resources.settings.rag_memory_ttl
    await memory.clear(101, conversation_id)
    await memory.save(102, conversation_id, version, [SCHOOL])
    assert not await memory.save(101, conversation_id, version, [SCHOOL])
    assert await memory.load(101, conversation_id, version) == []
    assert await memory.load(102, conversation_id, version)


@pytest.mark.integration
async def test_conversation_resolves_reference_from_grounded_result_only(resources):
    rag = resources.rag
    conversation_id = uuid4()
    first = await rag.query("浙江海洋大学在哪座城市？", 181, conversation_id=conversation_id)
    assert first["citations"]
    follow_up = await rag.query("它在哪里？", 181, conversation_id=conversation_id)
    assert "浙江海洋大学" in follow_up["retrieval_trace"]["rewritten_query"] and follow_up["citations"]
    for user_id, enabled in ((181, False), (182, True)):
        response = await rag.query("它在哪里？", user_id, conversation_id=conversation_id, use_memory=enabled)
        assert response["route"] == "clarify" and not response["citations"]


@pytest.mark.integration
async def test_degraded_result_is_not_cached_after_channel_recovers(resources, monkeypatch):
    service = resources.rag
    calls = 0

    async def execute(*args):
        nonlocal calls
        calls += 1
        return [source(service.s.data_version)], {
            "channel_runs": [{"status": "timeout" if calls == 1 else "ok"}],
            "router_assist": {}, "degraded_reasons": [], "channels": ["fulltext"],
        }

    monkeypatch.setattr(service, "_execute", execute)
    route = Route(kind="semantic_qa", entities=[SCHOOL])
    for _ in range(3):
        await service.retrieve("青岚学院校史", route, user_scope="cache-recovery-test")
    assert calls == 2
