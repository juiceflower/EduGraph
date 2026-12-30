"""6 strongly-typed read-only GraphRAG tools (MCP / OpenAI Function-Calling compatible).

All Neo4j / SQLite queries remain parameterized and whitelisted; the agent never writes raw Cypher or SQL.
"""

import asyncio
import json
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.rag.aliases import expand_university_aliases, extract_honors, normalize_province_names
from app.rag.catalog_discovery import discover
from app.rag.context_tiers import load_tiered_context
from app.rag.contracts import Evidence, Route
from app.rag.graph_ir import GraphQueryIR, SubgraphAccumulator, empty_subgraph
from app.rag.plan import make_plan
from app.rag.school_location import AMBIGUOUS_ALIASES, historical_candidates, retrieve_school_location
from app.rag.school_program import COURSE_TERMS, TRAINING_TERMS, retrieve_school_program
from app.rag.text_search import search_text


class ResolveEntitiesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query_text: str = Field(min_length=1, max_length=200, description="学校全称、简称、曾用名或专业/省份名称")
    region_hint: str | None = Field(default=None, max_length=30, description="可选地区线索，用于消歧如“西安”")


class GraphFilterSchoolsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    province: str | None = Field(default=None, max_length=30, description="高校所在省份，如“江苏”“广东”")
    honors: list[str] = Field(default_factory=list, max_length=4, description="办学层次标签，如['211工程','双一流']")
    major_name: str | None = Field(default=None, max_length=60, description="开设专业名称，如“国际经济与贸易”")
    discipline_name: str | None = Field(default=None, max_length=60, description="学科大类或小类名称")
    score_province: str | None = Field(default=None, max_length=30, description="考生生源地省份")
    year: int | None = Field(default=None, ge=2010, le=2030)
    category: str | None = Field(default=None, max_length=32, description="考生类别，如物理类/历史类/理科/文科/综合")
    score_min: float | None = Field(default=None, ge=0, le=900)
    score_max: float | None = Field(default=None, ge=0, le=900)
    aggregate: bool = Field(default=False, description="为 True 时做区域/学科/层次统计聚合而非列出高校明细")
    limit: int = Field(default=8, ge=1, le=12)


class CompareSchoolsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schools: list[str] = Field(min_length=2, max_length=4, description="2到4所高校全称或 entity_id")


class AdmissionsAndRankArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    school: str | None = Field(default=None, max_length=80, description="可选高校全称或 entity_id")
    major_name: str | None = Field(default=None, max_length=80, description="可选专业名称")
    province: str = Field(min_length=2, max_length=30, description="考生生源省份，如“北京”“江苏”“天津”")
    year: int | None = Field(default=None, ge=2010, le=2030)
    category: str | None = Field(default=None, max_length=32)
    degree: str | None = Field(default=None, max_length=20, description="本科或专科")
    batch: str | None = Field(default=None, max_length=40)
    score: float | None = Field(default=None, ge=0, le=900, description="一分一段查询分数")
    link_same_rank: bool = Field(default=True, description="查一分一段时是否联动同位次附近历史高校")


class DiscoverProgramsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topics: list[str] = Field(min_length=1, max_length=3, description="1到3个学习目标、课程、技能或岗位关键词")
    province: str | None = Field(default=None, max_length=30)
    degree: Literal["", "本科", "专科"] = ""
    honors: list[str] = Field(default_factory=list, max_length=3)
    schools: list[str] = Field(default_factory=list, max_length=4, description="可选限定高校名称列表")
    conjunctive: bool = Field(default=False, description="为 True 时要求同一专业资料同时满足全部 topics")


class SearchSchoolEvidenceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    school: str = Field(min_length=2, max_length=80, description="高校全称或 entity_id")
    focus_query: str = Field(min_length=2, max_length=150, description="想核查的办学特色、校史或专业培养问题")
    major_name: str | None = Field(default=None, max_length=80, description="若同时查询该校某专业培养/课程，填专业全称")
    context_level: Literal["L0", "L1", "L2"] = Field(default="L2", description="OpenViking 分层上下文级别")


TOOL_SPECS: list[tuple[str, str, type[BaseModel]]] = [
    (
        "resolve_entities",
        "解析高校全称、简称、多义简称或历史曾用名（如“华南工学院”“交大”“江西冶金学院”），返回已核验的 entity_id、现校名及校史来源。",
        ResolveEntitiesArgs,
    ),
    (
        "graph_filter_schools",
        "执行受控多跳图谱筛选或宏观社区统计：可联合筛选省份、985/211/双一流层次、专业、学科及历史分数段；设 aggregate=true 可做分布汇总。",
        GraphFilterSchoolsArgs,
    ),
    (
        "compare_schools_graph",
        "对 2 到 4 所高校执行精确图谱集合对比（共同学科、共同专业、各校独有学科与专业，并附各校 L1 概览）。",
        CompareSchoolsArgs,
    ),
    (
        "lookup_admissions_and_rank",
        "查询历史录取记录（高校分或专业分）或一分一段累计位次及同位次附近历史高校（严格历史快照，不做概率预测）。",
        AdmissionsAndRankArgs,
    ),
    (
        "discover_programs_by_goal",
        "按学习目标、课程、技能或岗位方向（支持任意新语义词）通过 FTS5+BGE向量+Qwen3重排 跨全目录反查有实际开设关系的专业。",
        DiscoverProgramsArgs,
    ),
    (
        "search_school_evidence",
        "读取指定高校的 L0/L1/L2 分层上下文、历史简介原文或该校特定专业开设实例的培养/课程原文。",
        SearchSchoolEvidenceArgs,
    ),
]


def openai_tool_definitions() -> list[dict]:
    """导出 OpenAI Function-Calling / MCP 兼容的工具定义清单。"""
    defs = []
    for name, desc, schema_cls in TOOL_SPECS:
        schema = schema_cls.model_json_schema()
        schema.pop("title", None)
        defs.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": desc,
                    "parameters": schema,
                },
            }
        )
    return defs


def merge_subgraphs(base: dict, incoming: dict, max_nodes: int = 65, max_edges: int = 130) -> dict:
    acc = SubgraphAccumulator(max_nodes=max_nodes, max_edges=max_edges)
    ppr = False
    for sg in (base, incoming):
        if not sg or not isinstance(sg, dict):
            continue
        ppr = ppr or bool((sg.get("stats") or {}).get("ppr_applied"))
        for n in sg.get("nodes") or []:
            acc.add_node(n["id"], n["name"], n["type"], role=n.get("role", "context"), score=n.get("score"))
        for e in sg.get("edges") or []:
            acc.add_edge(e["source"], e["target"], e["type"], e.get("provenance", "graph"))
    return acc.to_dict(ppr_applied=ppr)


async def _lookup_school(repo, name_or_id: str) -> dict | None:
    rows = await repo._read(
        "MATCH (u:University) WHERE u.entity_id = $v OR u.name = $v "
        "RETURN u{.entity_id,.name,.type,.province_name,.city_name} AS e LIMIT 1",
        {"v": name_or_id.strip()},
    )
    if rows:
        return rows[0]["e"]
    # 尝试简称展开
    expanded, _ = expand_university_aliases(name_or_id, [])
    if expanded != name_or_id:
        rows = await repo._read(
            "MATCH (u:University) WHERE u.name = $v "
            "RETURN u{.entity_id,.name,.type,.province_name,.city_name} AS e LIMIT 1",
            {"v": expanded.strip()},
        )
        if rows:
            return rows[0]["e"]
    return None


async def _lookup_province(repo, name: str | None) -> dict | None:
    if not name:
        return None
    short = normalize_province_names(name.strip())
    rows = await repo._read(
        "MATCH (p:Province) WHERE p.name = $n RETURN p{.entity_id,.name,.type} AS e LIMIT 1",
        {"n": short},
    )
    return rows[0]["e"] if rows else None


async def _lookup_major_or_discipline(repo, major_name: str | None, discipline_name: str | None):
    major = disc = None
    if major_name:
        rows = await repo._read(
            "MATCH (m:MajorConcept) WHERE m.name = $n OR m.name CONTAINS $n "
            "RETURN m{.entity_id,.name,.type} AS e ORDER BY CASE WHEN m.name = $n THEN 0 ELSE 1 END, size(m.name) LIMIT 1",
            {"n": major_name.strip()},
        )
        major = rows[0]["e"] if rows else None
    if discipline_name:
        rows = await repo._read(
            "MATCH (d:Discipline) WHERE d.name = $n OR d.name CONTAINS $n "
            "RETURN d{.entity_id,.name,.type} AS e ORDER BY CASE WHEN d.name = $n THEN 0 ELSE 1 END, size(d.name) LIMIT 1",
            {"n": discipline_name.strip()},
        )
        disc = rows[0]["e"] if rows else None
    return major, disc


class GraphRAGToolbox:
    """封装全部 6 个只读图谱与检索工具，统一做 Pydantic 校验、计时、证据收集与容错。"""

    def __init__(self, service):
        self.service = service
        self.repo = service.repo
        self.version = service.s.data_version

    async def execute(self, tool_name: str, raw_args: dict[str, Any], trace: dict, user_scope: str) -> dict:
        started = time.perf_counter()
        spec_map = {name: cls for name, _, cls in TOOL_SPECS}
        if tool_name not in spec_map:
            return {
                "ok": False,
                "error": f"unknown tool: {tool_name}",
                "summary": {"error": "未知工具"},
                "evidence": [],
                "subgraph": empty_subgraph(),
                "entities": [],
                "elapsed_ms": 0.0,
            }
        try:
            args = spec_map[tool_name].model_validate(raw_args or {})
        except Exception as exc:
            return {
                "ok": False,
                "error": f"invalid args: {type(exc).__name__}",
                "summary": {"error": "工具参数校验失败"},
                "evidence": [],
                "subgraph": empty_subgraph(),
                "entities": [],
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
            }

        try:
            if tool_name == "resolve_entities":
                out = await self._resolve_entities(args, trace)
            elif tool_name == "graph_filter_schools":
                out = await self._graph_filter_schools(args, trace)
            elif tool_name == "compare_schools_graph":
                out = await self._compare_schools_graph(args, trace)
            elif tool_name == "lookup_admissions_and_rank":
                out = await self._lookup_admissions_and_rank(args, trace)
            elif tool_name == "discover_programs_by_goal":
                out = await self._discover_programs_by_goal(args, trace)
            else:
                out = await self._search_school_evidence(args, trace, user_scope)
            out["ok"] = True
        except Exception as exc:
            out = {
                "ok": False,
                "error": type(exc).__name__,
                "summary": {"error": f"工具执行失败({type(exc).__name__})"},
                "evidence": [],
                "subgraph": empty_subgraph(),
                "entities": [],
            }
        out["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        return out

    async def _resolve_entities(self, args: ResolveEntitiesArgs, trace: dict) -> dict:
        q = args.query_text.strip()
        region = normalize_province_names(args.region_hint.strip()) if args.region_hint else ""
        # 1. 多义简称（如“交大”+“西安”）
        for alias, candidates in AMBIGUOUS_ALIASES.items():
            if q == alias or alias in q:
                rows = await self.repo._read(
                    "MATCH (u:University) WHERE u.name IN $names "
                    "RETURN u{.entity_id,.name,.type,.province_name,.city_name} AS e ORDER BY u.name",
                    {"names": list(candidates)},
                )
                schools = [r["e"] for r in rows]
                if region:
                    narrowed = [s for s in schools if region in (s.get("province_name") or "") or region in (s.get("city_name") or "")]
                    if narrowed:
                        schools = narrowed
                ev, sg, _ = await retrieve_school_location(self.repo, schools[:3], {"location_alias": alias}, self.version)
                return {
                    "summary": {"resolved": [{"entity_id": s["entity_id"], "name": s["name"], "city": s.get("city_name")} for s in schools], "ambiguous": len(schools) > 1},
                    "evidence": ev,
                    "subgraph": sg,
                    "entities": [{"entity_id": s["entity_id"], "name": s["name"], "type": "University"} for s in schools],
                }

        # 2. 直接校名 / 简称匹配
        direct = await _lookup_school(self.repo, q)
        if direct:
            ev, sg, _ = await retrieve_school_location(self.repo, [direct], {}, self.version)
            return {
                "summary": {"resolved": [direct], "match_type": "direct"},
                "evidence": ev,
                "subgraph": sg,
                "entities": [{"entity_id": direct["entity_id"], "name": direct["name"], "type": "University"}],
            }

        # 3. 历史曾用名校史反查
        hist = await historical_candidates(
            self.repo,
            q,
            self.version,
            [],
            index_search=lambda fn: self.service._run_channel(trace, "historical_fulltext", fn),
        )
        if hist:
            schools = [item["school"] for item in hist[:3]]
            ev, sg, _ = await retrieve_school_location(
                self.repo,
                schools,
                {"history_name": q, "history_matches": hist[:3], "history_count": len(hist)},
                self.version,
            )
            trace["channels"].append("text_to_entity_bridge")
            return {
                "summary": {
                    "former_name": q,
                    "resolved": [
                        {"entity_id": item["school"]["entity_id"], "name": item["school"]["name"], "relation": item["relation"]}
                        for item in hist[:3]
                    ],
                },
                "evidence": ev,
                "subgraph": sg,
                "entities": schools,
            }

        return {"summary": {"resolved": [], "note": f"未在目录或校史中匹配到“{q}”"}, "evidence": [], "subgraph": empty_subgraph(), "entities": []}

    async def _graph_filter_schools(self, args: GraphFilterSchoolsArgs, trace: dict) -> dict:
        prov = await _lookup_province(self.repo, args.province)
        score_prov = await _lookup_province(self.repo, args.score_province or (args.province if (args.score_min or args.score_max) else None))
        major, disc = await _lookup_major_or_discipline(self.repo, args.major_name, args.discipline_name)
        honors = extract_honors(" ".join(args.honors)) if args.honors else []
        op = "aggregate_summary" if args.aggregate else "multi_hop_filter"
        ir = GraphQueryIR(
            operation=op,
            province_id=prov["entity_id"] if prov else None,
            province_name=prov["name"] if prov else None,
            honors=honors,
            major_concept_id=major["entity_id"] if major else None,
            major_name=major["name"] if major else args.major_name,
            discipline_id=disc["entity_id"] if disc else None,
            discipline_name=disc["name"] if disc else args.discipline_name,
            score_province_id=score_prov["entity_id"] if score_prov else None,
            score_province_name=score_prov["name"] if score_prov else None,
            year=args.year,
            category=args.category,
            score_min=args.score_min,
            score_max=args.score_max,
            score_scope="major" if (major and (args.score_min or args.score_max)) else "school" if (args.score_min or args.score_max) else None,
            limit=args.limit,
            reason="Agentic 多跳图查询工具执行",
        )
        ev, sg, meta = await self.service.graph_engine.execute_ir(ir)
        trace["channels"].append(op)
        trace["graph_expansions"] = trace.get("graph_expansions", 0) + 1
        entities = [
            {"entity_id": e.entity_id, "name": e.title, "type": e.entity_type}
            for e in ev
            if e.entity_type == "University"
        ][:6]
        return {
            "summary": {
                "operation": op,
                "matched": len(ev),
                "items": [{"title": e.title, "text": e.text[:180], "evidence_id": e.evidence_id} for e in ev[:6]],
                "meta": {k: v for k, v in meta.items() if k != "hops"},
            },
            "evidence": ev,
            "subgraph": sg,
            "entities": entities,
        }

    async def _compare_schools_graph(self, args: CompareSchoolsArgs, trace: dict) -> dict:
        resolved = []
        for s in args.schools[:4]:
            ent = await _lookup_school(self.repo, s)
            if ent:
                resolved.append(ent)
        if len(resolved) < 2:
            return {
                "summary": {"error": "至少需要解析出2所真实高校才能对比", "resolved": [r["name"] for r in resolved]},
                "evidence": [],
                "subgraph": empty_subgraph(),
                "entities": resolved,
            }
        ir = GraphQueryIR(
            operation="set_compare",
            university_ids=[r["entity_id"] for r in resolved],
            university_names=[r["name"] for r in resolved],
            reason="Agentic 跨校图谱集合对比",
        )
        ev, sg, meta = await self.service.graph_engine.execute_ir(ir)
        # 并行补充每所高校的 L1 分层概览（OpenViking 模式）
        l1_results = await asyncio.gather(
            *(load_tiered_context(self.repo, r["entity_id"], "L1", self.version) for r in resolved[:3])
        )
        for res in l1_results:
            ev.extend(res.get("evidence") or [])
            sg = merge_subgraphs(sg, res.get("subgraph") or {})
        trace["channels"].append("graph_set_compare")
        trace["graph_expansions"] = trace.get("graph_expansions", 0) + 1
        return {
            "summary": {
                "schools": [r["name"] for r in resolved],
                "common_disciplines": meta.get("common_disciplines"),
                "common_majors": meta.get("common_majors"),
                "l1_overviews": [r["summary"] for r in l1_results if r.get("summary")],
            },
            "evidence": ev,
            "subgraph": sg,
            "entities": [{"entity_id": r["entity_id"], "name": r["name"], "type": "University"} for r in resolved],
        }

    async def _lookup_admissions_and_rank(self, args: AdmissionsAndRankArgs, trace: dict) -> dict:
        prov = await _lookup_province(self.repo, args.province)
        if not prov:
            return {"summary": {"error": f"未识别生源省份：{args.province}"}, "evidence": [], "subgraph": empty_subgraph(), "entities": []}
        if args.score is not None and not args.school:
            avail_rows = await self.repo._read(
                "MATCH (t:FractionalTable)-[:FOR_PROVINCE]->(p:Province {entity_id: $pid}) "
                "RETURN DISTINCT t.year AS year, t.category AS category, t.degree AS degree "
                "ORDER BY t.year DESC, t.category LIMIT 12",
                {"pid": prov["entity_id"]},
            )
            chosen_year = args.year
            chosen_cat = args.category
            chosen_deg = args.degree
            # 若用户未指定年份，自动选择该省该科类最新历史快照年份
            if chosen_year is None and avail_rows:
                cat_rows = [r for r in avail_rows if not chosen_cat or r["category"] == chosen_cat]
                chosen_year = (cat_rows or avail_rows)[0]["year"]
            # 若该省分段表为“不分层次”（如江苏）或用户未传层次，按实际库中口径对齐
            same_yc = [
                r for r in avail_rows
                if r["year"] == chosen_year and (not chosen_cat or r["category"] == chosen_cat)
            ]
            if same_yc:
                if not chosen_deg or not any(r["degree"] == chosen_deg for r in same_yc):
                    chosen_deg = next((r["degree"] for r in same_yc if r["degree"] in ("本科", "不分层次")), same_yc[0]["degree"])
                if not chosen_cat:
                    chosen_cat = same_yc[0]["category"]

            ir = GraphQueryIR(
                operation="fractional_linkage",
                score_province_id=prov["entity_id"],
                score_province_name=prov["name"],
                year=chosen_year,
                category=chosen_cat,
                degree=chosen_deg,
                score_exact=args.score,
                rank_linkage=args.link_same_rank,
                reason="Agentic 一分一段历史位次与同位次高校联动",
            )
            ev, sg, meta = await self.service.graph_engine.execute_ir(ir)
            trace["channels"].append("fractional_linkage")
            return {
                "summary": {
                    "operation": "fractional_linkage",
                    "used_params": {"province": prov["name"], "year": chosen_year, "category": chosen_cat, "degree": chosen_deg, "score": args.score},
                    "records": len(ev),
                    "cumulative_rank": meta.get("cumulative_rank"),
                    "message": meta.get("message"),
                    "available_tables": avail_rows[:8] if not ev else None,
                    "items": [{"title": e.title, "text": e.text[:160]} for e in ev[:5]],
                },
                "evidence": ev,
                "subgraph": sg,
                "entities": [{"entity_id": e.entity_id, "name": e.title, "type": e.entity_type} for e in ev if e.entity_type == "University"][:5],
            }

        school = await _lookup_school(self.repo, args.school) if args.school else None
        if not school:
            return {"summary": {"error": "请提供准确的高校名称或一分一段分数"}, "evidence": [], "subgraph": empty_subgraph(), "entities": []}

        if args.major_name:
            major, _ = await _lookup_major_or_discipline(self.repo, args.major_name, None)
            ir = GraphQueryIR(
                operation="major_score_lookup",
                university_ids=[school["entity_id"]],
                university_names=[school["name"]],
                major_concept_id=major["entity_id"] if major else None,
                major_name=major["name"] if major else args.major_name,
                score_province_id=prov["entity_id"],
                score_province_name=prov["name"],
                year=args.year,
                category=args.category,
                batch=args.batch,
                reason="Agentic 专业历史录取查询",
            )
            ev, sg, meta = await self.service.graph_engine.execute_ir(ir)
            trace["channels"].append("major_score_lookup")
            return {
                "summary": {"operation": "major_score_lookup", "records": len(ev), "items": [e.text[:180] for e in ev[:5]]},
                "evidence": ev,
                "subgraph": sg,
                "entities": [{"entity_id": school["entity_id"], "name": school["name"], "type": "University"}],
            }

        # 院校级历史录取分
        rows = await self.repo._read(
            """
            MATCH (s:ScoreRecord {university_id: $uid, province_id: $pid})
            WHERE ($year IS NULL OR s.year = $year)
              AND ($category IS NULL OR s.category = $category)
              AND ($batch IS NULL OR s.batch = $batch)
            RETURN s{.record_id,.year,.category,.batch,.enrollment_type,.score,.rank,.low_score_raw,.source_record_id} AS rec
            ORDER BY s.year DESC, s.score DESC LIMIT 6
            """,
            {"uid": school["entity_id"], "pid": prov["entity_id"], "year": args.year, "category": args.category, "batch": args.batch},
        )
        ev = []
        sg = SubgraphAccumulator()
        sg.add_node(school["entity_id"], school["name"], "University", role="seed")
        sg.add_node(prov["entity_id"], prov["name"], "Province", role="context")
        for r in rows:
            rec = r["rec"]
            payload = {"university_name": school["name"], "province_name": prov["name"], **rec}
            ev.append(
                Evidence(
                    evidence_id="score-" + rec["record_id"],
                    entity_id=school["entity_id"],
                    entity_type="University",
                    title=school["name"],
                    text=json.dumps(payload, ensure_ascii=False),
                    source_record_id=rec.get("source_record_id") or rec["record_id"],
                    field_path="lowScore",
                    data_version=self.version,
                    source_kind="structured",
                )
            )
            sid = f"score-node-{rec['record_id']}"
            sg.add_node(sid, f"{rec['year']} {rec['category']} {rec.get('score')}分", "ScoreRecord", role="matched")
            sg.add_edge(school["entity_id"], sid, "HAS_SCORE")
        trace["channels"].append("structured_score")
        return {
            "summary": {"operation": "school_score_lookup", "records": len(ev), "items": [e.text[:180] for e in ev[:4]]},
            "evidence": ev,
            "subgraph": sg.to_dict(),
            "entities": [{"entity_id": school["entity_id"], "name": school["name"], "type": "University"}],
        }

    async def _discover_programs_by_goal(self, args: DiscoverProgramsArgs, trace: dict) -> dict:
        rev = await asyncio.to_thread(self.service.catalog_index.revision)
        if not rev:
            return {"summary": {"error": "专业内容索引暂未就绪"}, "evidence": [], "subgraph": empty_subgraph(), "entities": []}
        school_ids = []
        for s in args.schools:
            ent = await _lookup_school(self.repo, s)
            if ent:
                school_ids.append(ent["entity_id"])
        prov = normalize_province_names(args.province.strip()) if args.province else ""
        honors = tuple(extract_honors(" ".join(args.honors))) if args.honors else ()
        req = {
            "revision": rev,
            "topics": [t.strip() for t in args.topics if t.strip()],
            "strict": args.conjunctive and len(args.topics) >= 2,
            "field": "",
            "scope": {"schools": tuple(school_ids), "province": prov, "degree": args.degree, "honors": honors},
        }
        ev, matches, sg = await discover(self.service, req, trace, evidence_budget=6)
        trace["channels"].append("catalog_passages")
        if matches:
            trace["catalog_matches"] = matches
        return {
            "summary": {
                "matched_count": len(matches),
                "matches": [
                    {
                        "school": m["school"],
                        "major": m["title"],
                        "scope": m["scope"],
                        "shared_schools": m["shared_schools"],
                        "evidence_ids": m["evidence_ids"],
                    }
                    for m in matches
                ],
            },
            "evidence": ev,
            "subgraph": sg,
            "entities": [{"entity_id": m["school_id"], "name": m["school"], "type": "University"} for m in matches],
        }

    async def _search_school_evidence(self, args: SearchSchoolEvidenceArgs, trace: dict, user_scope: str) -> dict:
        school = await _lookup_school(self.repo, args.school)
        if not school:
            return {"summary": {"error": f"未找到高校：{args.school}"}, "evidence": [], "subgraph": empty_subgraph(), "entities": []}

        ev: list[Evidence] = []
        sg = empty_subgraph()
        summary: dict[str, Any] = {"school": school["name"], "level": args.context_level}

        # 1. 若同时指定了本校某专业（如解决 qa-02 倒装问法），精确核验本校开设与培养原文！
        if args.major_name:
            terms = list(COURSE_TERMS) if any(w in args.focus_query for w in ("课程", "主干", "主修", "学什么")) else list(TRAINING_TERMS)
            prog_req = {"school": school["name"], "selection": "named", "name": args.major_name.strip(), "terms": terms}
            p_ev, p_sg, p_meta = await retrieve_school_program(
                self.repo,
                school,
                prog_req,
                self.version,
                run_channel=lambda name, fn: self.service._run_channel(trace, name, fn),
            )
            ev.extend(p_ev)
            sg = merge_subgraphs(sg, p_sg)
            summary["school_program_status"] = p_meta["program_status"]
            trace["channels"].append("school_program")

        # 2. 按 OpenViking 分层上下文加载（L0 / L1 / L2）
        tiered = await load_tiered_context(self.repo, school["entity_id"], args.context_level, self.version, query_hint=args.focus_query)
        ev.extend(tiered.get("evidence") or [])
        sg = merge_subgraphs(sg, tiered.get("subgraph") or {})
        summary["tiered_summary"] = tiered.get("summary")

        # 3. 当需要 L2 语义原文时，同时走并行双路检索（带熔断）补充最相关片段
        if args.context_level == "L2":
            route = Route(kind="semantic_qa", entities=[{"entity_id": school["entity_id"], "name": school["name"], "type": "University"}])
            plan = make_plan(args.focus_query, route, "adaptive")
            text_ev = await search_text(self.service, args.focus_query, route, plan, "adaptive", [school["entity_id"]], trace, user_scope)
            ev.extend(text_ev[:4])

        dedup = list({e.evidence_id: e for e in ev}.values())
        return {
            "summary": {**summary, "evidence_count": len(dedup), "snippets": [{"id": e.evidence_id, "title": e.title, "preview": e.text[:120]} for e in dedup[:5]]},
            "evidence": dedup[:6],
            "subgraph": sg,
            "entities": [{"entity_id": school["entity_id"], "name": school["name"], "type": "University"}],
        }
