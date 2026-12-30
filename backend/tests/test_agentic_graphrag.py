"""Agentic GraphRAG 3.0 核心测试：BGE 向量混合发现、L0/L1/L2 分层上下文、6 工具编排、声明级核验与双时态长期记忆。"""

import json
import uuid

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import delete, select

from app.main import app
from app.models import AppUser, UserMemoryFact
from app.providers.models import HTTPModelProvider
from app.rag.agent import is_complex_compositional_query
from app.rag.catalog_discovery import discover
from app.rag.context_tiers import load_tiered_context
from app.rag.contracts import Evidence
from app.rag.memory import extract_user_memory_facts
from app.rag.tools import GraphRAGToolbox, openai_tool_definitions
from app.rag.verifier import synthesize_and_verify, verify_claims_funnel
from app.services.auth import session_key


def _configure_llm(service, *, enabled: bool = True):
    service.s = service.s.model_copy(
        update={
            "rag_cache_enabled": False,
            "rag_agentic_enabled": True,
            "llm_base_url": "https://unit.invalid" if enabled else "",
            "llm_model": "unit-agentic",
            "llm_api_key": SecretStr("unit-key"),
        }
    )


def test_openai_tool_definitions_and_complexity_detector():
    defs = openai_tool_definitions()
    names = [d["function"]["name"] for d in defs]
    assert names == [
        "resolve_entities",
        "graph_filter_schools",
        "compare_schools_graph",
        "lookup_admissions_and_rank",
        "discover_programs_by_goal",
        "search_school_evidence",
    ]
    assert is_complex_compositional_query("前身叫华南工学院的学校和东南大学对比有什么共同学科？")
    assert is_complex_compositional_query("江苏物理类615分一分一段位次是多少，想学自动驾驶有哪些专业？")
    assert not is_complex_compositional_query("北京大学在哪个城市？")


def test_extract_user_memory_facts_ignores_impersonal_queries():
    assert extract_user_memory_facts("2024年江苏物理类615分一分一段位次是多少？") == []
    assert extract_user_memory_facts("南京大学计算机科学与技术专业主干课程有哪些？") == []

    first = {
        f["fact_key"]: f["fact_value"]
        for f in extract_user_memory_facts("我是江苏物理类考生，615分，偏好江浙沪211，对机器人很感兴趣，不考虑民办")
    }
    assert first["home_province"] == "江苏"
    assert first["exam_category"] == "物理类"
    assert first["score_target"] == "615"
    assert first["preferred_region"] == "江浙沪"
    assert "211工程" in first["preferred_honor"]
    assert first["career_interest"] == "机器人"
    assert first["excluded_preference"] == "民办"

    update = {f["fact_key"]: f["fact_value"] for f in extract_user_memory_facts("模考涨到640分了，帮我按我的情况查查")}
    assert update == {"score_target": "640"}


async def test_catalog_vector_hybrid_discovery_handles_ood_query_with_scope(resources):
    rag = resources.rag
    rev = rag.catalog_index.revision()
    if not rev or not rag.catalog_vectors.available_for(rev):
        pytest.skip("本地 catalog-v8 向量索引未构建")

    # 预热本地 BGE 编码器（生产环境由 lifespan 后台预热），测试零硬编码同义词覆盖的 OOD 语义词
    await rag.models.load_encoder()
    rag.s = rag.s.model_copy(update={"rag_catalog_ranker": "lexical", "rag_catalog_vector_enabled": True})

    # 1. 全局 OOD 泛化：无词面重合的“自动驾驶感知算法”能召回智能车辆工程/智能感知工程
    trace_global = {"channels": [], "degraded_reasons": [], "channel_runs": [], "stages": {}}
    req_global = {
        "revision": rev,
        "topics": ["自动驾驶感知算法"],
        "strict": False,
        "field": "",
        "scope": {"schools": (), "province": "", "degree": "本科", "honors": ()},
    }
    ev_g, matches_g, _ = await discover(rag, req_global, trace_global, evidence_budget=6)
    assert "catalog_vector" in trace_global["channels"]
    assert matches_g and ev_g
    assert any(any(k in m["title"] for k in ("智能车辆", "智能感知", "无人", "汽车", "自动化")) for m in matches_g)

    # 2. 严格 CatalogScope 隔离：限定江苏本科，OOD 语义词“核电站安全防护与反应堆”绝不泄露外省高校
    trace = {"channels": [], "degraded_reasons": [], "channel_runs": [], "stages": {}}
    req = {
        "revision": rev,
        "topics": ["核电站安全防护与反应堆"],
        "strict": False,
        "field": "",
        "scope": {"schools": (), "province": "江苏", "degree": "本科", "honors": ()},
    }
    evidence, matches, _ = await discover(rag, req, trace, evidence_budget=6)
    assert "catalog_vector" in trace["channels"]
    assert matches and evidence
    school_ids = [m["school_id"] for m in matches]
    rows = await rag.repo._read(
        "MATCH (u:University) WHERE u.entity_id IN $ids RETURN u.province_name AS prov",
        {"ids": school_ids},
    )
    assert rows and all(r["prov"] == "江苏" for r in rows)


async def test_tiered_context_l0_l1_l2_progressive_disclosure(resources):
    repo = resources.rag.repo
    version = resources.settings.data_version
    rows = await repo._read("MATCH (u:University {name: '南京航空航天大学'}) RETURN u.entity_id AS id LIMIT 1", {})
    assert rows
    uid = rows[0]["id"]

    l0 = await load_tiered_context(repo, uid, "L0", version)
    l1 = await load_tiered_context(repo, uid, "L1", version)
    l2 = await load_tiered_context(repo, uid, "L2", version, query_hint="航空航天 办学特色")

    assert l0["found"] and l0["level"] == "L0"
    assert "disciplines" not in l0["summary"]
    assert l1["found"] and l1["summary"]["imported_offering_count"] > 0
    assert l1["summary"]["discipline_count"] > 0
    assert len(l1["subgraph"]["edges"]) > 0
    assert l2["found"] and l2["summary"]["l2_chunks_loaded"] > 0
    assert any(e.source_kind == "text" for e in l2["evidence"])


async def test_toolbox_validation_and_real_graph_execution(resources):
    toolbox = GraphRAGToolbox(resources.rag)
    trace = {"channels": [], "degraded_reasons": [], "channel_runs": []}

    bad_tool = await toolbox.execute("drop_database", {}, trace, "u1")
    assert not bad_tool["ok"]

    bad_args = await toolbox.execute("resolve_entities", {"query_text": "北大", "cypher": "MATCH (n) RETURN n"}, trace, "u1")
    assert not bad_args["ok"]

    # 多义简称 + 地区消歧
    amb = await toolbox.execute("resolve_entities", {"query_text": "交大", "region_hint": "西安"}, trace, "u1")
    assert amb["ok"] and amb["summary"]["resolved"][0]["name"] == "西安交通大学"

    # 历史曾用名反查
    hist = await toolbox.execute("resolve_entities", {"query_text": "华南工学院"}, trace, "u1")
    assert hist["ok"] and any(x["name"] == "华南理工大学" for x in hist["summary"]["resolved"])

    # 跨校图谱集合对比
    cmp_res = await toolbox.execute("compare_schools_graph", {"schools": ["华南理工大学", "东南大学"]}, trace, "u1")
    assert cmp_res["ok"] and cmp_res["summary"]["common_disciplines"] > 0
    assert cmp_res["evidence"] and cmp_res["subgraph"]["nodes"]

    # 解决 qa-02 倒装问法：同时核验学校概况 + 指定本校专业
    prog = await toolbox.execute(
        "search_school_evidence",
        {
            "school": "南京航空航天大学",
            "major_name": "飞行器控制与信息工程",
            "focus_query": "办学特色与飞行器控制与信息工程培养内容",
            "context_level": "L1",
        },
        trace,
        "u1",
    )
    assert prog["ok"] and prog["summary"]["school_program_status"] == "matched"
    assert any(e.field_path == "description" for e in prog["evidence"])


async def test_claim_verifier_catches_hallucinated_number_and_nli_contradiction():
    ev = [
        Evidence(
            evidence_id="ev-1",
            entity_id="u-1",
            entity_type="University",
            title="青岚大学",
            text="青岚大学位于江苏南京，2024年物理类本科批最低分为659分，位次为1820名，是双一流高校。",
            source_record_id="src-1",
            field_path="intro",
            data_version="v1",
        )
    ]
    # 1. 准确陈述 + 数值一致 -> supported
    good = await verify_claims_funnel(
        "青岚大学位于江苏南京，2024年物理类最低分为659分，位次1820名 [ev-1]。",
        ev,
        entailment_scorer=lambda pairs: _async_const([0.92] * len(pairs)),
    )
    assert good["supported_claims"] == 1 and good["unsupported_claims"] == 0

    # 2. 编造分数 680 -> 确定性数值守卫直接拦截，即使 NLI 给高分也判 unsupported
    bad_num = await verify_claims_funnel(
        "青岚大学2024年物理类最低分为680分 [ev-1]。",
        ev,
        entailment_scorer=lambda pairs: _async_const([0.95] * len(pairs)),
    )
    assert bad_num["unsupported_claims"] == 1
    assert bad_num["claims"][0]["numeric_ok"] is False
    assert "680" in bad_num["claims"][0]["missing_numbers"]

    # 3. 数值一致但语义矛盾 -> 本地 NLI 蕴含分低于阈值 -> unsupported
    bad_nli = await verify_claims_funnel(
        "青岚大学已于2024年停止招收所有物理类本科生 [ev-1]。",
        ev,
        entailment_scorer=lambda pairs: _async_const([0.08] * len(pairs)),
        threshold=0.45,
    )
    assert bad_nli["unsupported_claims"] == 1
    assert bad_nli["verifier"] == "qwen3_entailment+numeric_guard"


async def _async_const(values):
    return values


async def test_synthesize_and_verify_self_repairs_once(resources, monkeypatch):
    service = resources.rag
    _configure_llm(service, enabled=True)
    version = service.s.data_version
    ev = [
        Evidence(
            evidence_id="ev-school-1",
            entity_id="u-1",
            entity_type="University",
            title="南京航空航天大学",
            text="南京航空航天大学创建于1952年，是工业和信息化部直属的全国重点大学，入选211工程与双一流。",
            source_record_id="src-nuaa-1",
            field_path="intro",
            data_version=version,
        )
    ]
    calls = {"n": 0}

    async def fake_generate(self, messages, max_tokens, extra_body=None):
        calls["n"] += 1
        if calls["n"] == 1:
            # 第一次故意编造 1998 年
            content = "南京航空航天大学创建于1998年，入选双一流建设高校 [E1]。"
        else:
            # 收到核验修订反馈后修正为 1952 年
            assert "1998" in messages[-1]["content"]
            content = "南京航空航天大学创建于1952年，是工业和信息化部直属高校，入选211工程与双一流 [E1]。"
        return {
            "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 30, "total_tokens": 80},
        }

    monkeypatch.setattr(HTTPModelProvider, "generate", fake_generate)
    trace = {"degraded_reasons": []}
    answer, cited, usage, report = await synthesize_and_verify(service, "南京航空航天大学建校时间和层次？", ev, trace)
    assert calls["n"] == 2
    assert "1952" in answer and "1998" not in answer
    assert cited == ["ev-school-1"]
    assert report["repaired"] is True
    assert report["unsupported_claims"] == 0
    assert "grounding_self_repaired" in trace["degraded_reasons"]
    assert usage["total_tokens"] == 160


async def test_agentic_loop_parallel_tools_live_sse_and_probability_guard(resources, monkeypatch):
    service = resources.rag
    _configure_llm(service, enabled=True)

    # 1. 概率预测硬红线：即使强制 answer_mode="agentic" 也绝不进入 Agent 猜概率
    refused = await service.query("我考了620分能稳上南京大学吗？录取概率有多大？", "agent-guard-user", answer_mode="agentic")
    assert refused["route"] == "insufficient_evidence"

    # 2. 真实多步 Agentic 工具并行规划 + 流式 agent_step 事件 + 声明核验
    step_calls = {"n": 0}

    async def fake_generate(self, messages, max_tokens, extra_body=None):
        step_calls["n"] += 1
        # 有 tools 参数表示是规划器步骤；无 tools 参数表示进入最终归纳核验
        if extra_body and "tools" in extra_body:
            if step_calls["n"] == 1:
                return {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "tc-1",
                                        "type": "function",
                                        "function": {
                                            "name": "resolve_entities",
                                            "arguments": json.dumps({"query_text": "华南工学院"}, ensure_ascii=False),
                                        },
                                    },
                                    {
                                        "id": "tc-2",
                                        "type": "function",
                                        "function": {
                                            "name": "resolve_entities",
                                            "arguments": json.dumps({"query_text": "交大", "region_hint": "西安"}, ensure_ascii=False),
                                        },
                                    },
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140},
                }
            if step_calls["n"] == 2:
                return {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "tc-3",
                                        "type": "function",
                                        "function": {
                                            "name": "compare_schools_graph",
                                            "arguments": json.dumps({"schools": ["华南理工大学", "西安交通大学"]}, ensure_ascii=False),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 150, "completion_tokens": 30, "total_tokens": 180},
                }
            return {
                "choices": [{"message": {"content": "已收集两校校史与学科对比证据。"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 160, "completion_tokens": 15, "total_tokens": 175},
            }
        # 最终归纳阶段
        return {
            "choices": [
                {
                    "message": {
                        "content": "华南工学院对应现今的华南理工大学，西安地区的交大对应西安交通大学，两校在多个学科与专业上存在重合 [E1]。"
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 180, "completion_tokens": 45, "total_tokens": 225},
        }

    monkeypatch.setattr(HTTPModelProvider, "generate", fake_generate)
    frames = [
        frame
        async for frame in service.query_stream(
            "前身叫华南工学院的学校和西安的交大对比有什么共同学科？",
            "agent-parallel-user",
            answer_mode="agentic",
        )
    ]
    events = [f["event"] for f in frames]
    assert "agent_step" in events
    agent_steps = [f["data"] for f in frames if f["event"] == "agent_step"]
    assert [s["tool"] for s in agent_steps] == ["resolve_entities", "resolve_entities", "compare_schools_graph"]
    assert all(s["status"] == "ok" for s in agent_steps)
    done = frames[-1]["data"]
    assert done["route"] == "agentic_graphrag"
    assert done["citations"]
    assert done["retrieval_trace"]["subgraph"]["nodes"]
    assert done["retrieval_trace"]["grounding"]["method"] in ("claim_verification", "source_spans_fallback")


async def test_bitemporal_long_term_memory_api_and_user_isolation():
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Origin": "http://127.0.0.1:5173"},
        ) as client_a,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Origin": "http://127.0.0.1:5173"},
        ) as client_b,
    ):
        u_a = "mem-a-" + uuid.uuid4().hex[:12]
        u_b = "mem-b-" + uuid.uuid4().hex[:12]
        for client, uname in ((client_a, u_a), (client_b, u_b)):
            payload = {"username": uname, "password": "Valid-Test-12345", "email": f"{uname}@example.test"}
            assert (await client.post("/api/v1/auth/register", json=payload)).status_code == 200
            assert (await client.post("/api/v1/auth/login", json={"username": uname, "password": payload["password"]})).status_code == 200

        try:
            r = app.state.resources
            async with r.sessions() as db:
                user_a = (await db.scalars(select(AppUser).where(AppUser.username == u_a))).one()

            # Turn 1: 写入 615 分与江苏物理类
            await r.rag.long_term_memory.upsert_facts(
                user_a.id,
                extract_user_memory_facts("我是江苏物理类考生，615分，对机器人感兴趣"),
                "我是江苏物理类考生，615分，对机器人感兴趣",
            )
            # Turn 2: 分数演进 615 -> 640，旧记录必须变为 superseded 而非静默覆盖
            await r.rag.long_term_memory.upsert_facts(
                user_a.id,
                extract_user_memory_facts("模考涨到640分了"),
                "模考涨到640分了",
            )

            active_resp = await client_a.get("/api/v1/rag/memory")
            assert active_resp.status_code == 200
            active_items = active_resp.json()["data"]["items"]
            score_active = [x for x in active_items if x["fact_key"] == "score_target"]
            assert len(score_active) == 1 and score_active[0]["fact_value"] == "640"

            hist_resp = await client_a.get("/api/v1/rag/memory?include_history=true")
            hist_items = hist_resp.json()["data"]["items"]
            score_hist = [x for x in hist_items if x["fact_key"] == "score_target"]
            assert len(score_hist) == 2
            old_row = next(x for x in score_hist if x["fact_value"] == "615")
            assert old_row["status"] == "superseded" and old_row["superseded_at"] is not None

            # 跨用户隔离：User B 看不到也删不掉 User A 的记忆
            b_list = await client_b.get("/api/v1/rag/memory")
            assert b_list.json()["data"]["items"] == []
            assert (await client_b.delete(f"/api/v1/rag/memory/{score_active[0]['id']}")).status_code == 204
            still_there = await client_a.get("/api/v1/rag/memory")
            assert any(x["id"] == score_active[0]["id"] for x in still_there.json()["data"]["items"])

            # User A 自己删除单条与清空全部
            assert (await client_a.delete(f"/api/v1/rag/memory/{score_active[0]['id']}")).status_code == 204
            after_del = await client_a.get("/api/v1/rag/memory")
            assert all(x["fact_key"] != "score_target" for x in after_del.json()["data"]["items"])
            assert (await client_a.delete("/api/v1/rag/memory")).status_code == 204
            assert (await client_a.get("/api/v1/rag/memory")).json()["data"]["items"] == []
        finally:
            r = app.state.resources
            for client in (client_a, client_b):
                for cookie in client.cookies.jar:
                    if cookie.name == "eg_session":
                        await r.redis.delete(session_key(cookie.value))
            async with r.sessions.begin() as db:
                ids = (await db.scalars(select(AppUser.id).where(AppUser.username.in_([u_a, u_b])))).all()
                await db.execute(delete(UserMemoryFact).where(UserMemoryFact.user_id.in_(ids)))
                await db.execute(delete(AppUser).where(AppUser.id.in_(ids)))
