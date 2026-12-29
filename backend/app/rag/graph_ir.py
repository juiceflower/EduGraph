"""受控多跳图查询 IR、白名单 Cypher 编译器、局部子图 PPR 排序与一分一段/专业分联动引擎。

所有数据库查询均为固定参数化模板，绝不接受模型或用户输入拼接 Cypher。
"""

import asyncio
import hashlib
import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.data.fractional import bands
from app.rag.aliases import extract_honors, normalize_province_names
from app.rag.contracts import Evidence, SourceRecord
from app.rag.retrieval import UNAVAILABLE

EDGE_LABELS_ZH: dict[str, str] = {
    "LOCATED_IN": "位于",
    "BELONGS_TO": "归属",
    "HAS_DISCIPLINE": "关联学科",
    "OFFERS": "开设专业",
    "INSTANCE_OF": "对应专业概念",
    "HAS_SCORE": "历史高校分",
    "HAS_MAJOR_SCORE": "历史专业分",
    "FOR_PROVINCE": "对应省份",
    "COMMON_DISCIPLINE": "共同学科",
    "COMMON_MAJOR": "共同专业",
    "RANK_NEAR": "同位次历史对照",
    "COMMUNITY_STAT": "聚合统计",
}


class GraphQueryIR(BaseModel):
    """严格受限的图查询中间表示（IR）；由后端确定性编译为白名单参数化 Cypher。"""

    model_config = ConfigDict(extra="forbid")
    operation: Literal[
        "multi_hop_filter",
        "set_compare",
        "aggregate_summary",
        "fractional_linkage",
        "major_score_lookup",
    ]
    university_ids: list[str] = Field(default_factory=list, max_length=4)
    university_names: list[str] = Field(default_factory=list, max_length=4)
    province_id: str | None = None
    province_name: str | None = None
    city_id: str | None = None
    city_name: str | None = None
    honors: list[str] = Field(default_factory=list, max_length=4)
    major_concept_id: str | None = None
    major_name: str | None = None
    major_offering_id: str | None = None
    discipline_id: str | None = None
    discipline_name: str | None = None
    score_province_id: str | None = None
    score_province_name: str | None = None
    year: int | None = Field(default=None, ge=2010, le=2030)
    category: str | None = Field(default=None, max_length=32)
    degree: str | None = Field(default=None, max_length=20)
    batch: str | None = Field(default=None, max_length=40)
    enrollment_type: str | None = Field(default=None, max_length=40)
    score_scope: Literal["school", "major"] | None = None
    rank_linkage: bool = False
    score_exact: float | None = Field(default=None, ge=0, le=900)
    score_min: float | None = Field(default=None, ge=0, le=900)
    score_max: float | None = Field(default=None, ge=0, le=900)
    rank_max: int | None = Field(default=None, ge=1, le=2000000)
    limit: int = Field(default=8, ge=1, le=12)
    unresolved_conditions: list[str] = Field(default_factory=list, max_length=8)
    reason: str = ""

    def missing_conditions(self) -> list[str]:
        scored = self.score_min is not None or self.score_max is not None or self.score_exact is not None
        if self.operation not in ("fractional_linkage", "major_score_lookup") and not (
            self.operation == "multi_hop_filter" and scored
        ):
            return self.unresolved_conditions.copy()
        fields = [
            (self.score_province_id, "生源省份"),
            (self.year, "年份"),
            (self.category, "考生类别"),
        ]
        if self.operation == "fractional_linkage":
            fields += [(self.degree, "层次"), (self.score_exact, "具体分数")]
        if self.operation == "multi_hop_filter":
            fields.append((self.score_scope, "院校最低分或专业最低分"))
            if self.score_scope == "major":
                fields.append((self.major_concept_id or self.major_offering_id, "可识别的专业全称"))
        return self.unresolved_conditions + [label for value, label in fields if value is None]


def _stable_id(prefix: str, payload: dict) -> str:
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf8")
    ).hexdigest()
    return f"{prefix}-{digest[:32]}"


def empty_subgraph() -> dict:
    return {"nodes": [], "edges": [], "stats": {"node_count": 0, "edge_count": 0, "ppr_applied": False}}


class SubgraphAccumulator:
    """构建供前端 ECharts 直接渲染的去重、有界证据子图。"""

    def __init__(self, max_nodes: int = 60, max_edges: int = 120):
        self.max_nodes = max_nodes
        self.max_edges = max_edges
        self.nodes: dict[str, dict] = {}
        self.edges: dict[tuple[str, str, str], dict] = {}

    def add_node(
        self,
        node_id: str,
        name: str,
        node_type: str,
        role: str = "context",
        score: float | None = None,
    ):
        if not node_id:
            return
        if node_id in self.nodes:
            # 更高优先级的角色（seed / shared / matched）覆盖普通 context
            priority = {"seed": 4, "shared": 3, "matched": 2, "unique": 1, "context": 0}
            if priority.get(role, 0) > priority.get(self.nodes[node_id]["role"], 0):
                self.nodes[node_id]["role"] = role
            if score is not None:
                self.nodes[node_id]["score"] = round(score, 4)
            return
        if len(self.nodes) >= self.max_nodes:
            return
        entry = {"id": node_id, "name": name or node_id, "type": node_type, "role": role}
        if score is not None:
            entry["score"] = round(score, 4)
        self.nodes[node_id] = entry

    def add_edge(self, source: str, target: str, rel_type: str, provenance: str = "graph"):
        if not source or not target or source == target:
            return
        if source not in self.nodes or target not in self.nodes:
            return
        key = (source, rel_type, target)
        if key in self.edges or len(self.edges) >= self.max_edges:
            return
        self.edges[key] = {
            "source": source,
            "target": target,
            "type": rel_type,
            "label": EDGE_LABELS_ZH.get(rel_type, rel_type),
            "provenance": provenance,
        }

    def to_dict(self, ppr_applied: bool = False) -> dict:
        return {
            "nodes": list(self.nodes.values()),
            "edges": list(self.edges.values()),
            "stats": {
                "node_count": len(self.nodes),
                "edge_count": len(self.edges),
                "ppr_applied": ppr_applied,
            },
        }


def compute_ppr(
    adjacency: dict[str, list[tuple[str, float]]],
    seeds: dict[str, float],
    alpha: float = 0.70,
    iterations: int = 15,
) -> dict[str, float]:
    """在局部图谱邻域上执行轻量 Personalized PageRank（幂迭代，毫秒级）。"""
    nodes = list(adjacency.keys())
    if not nodes or not seeds:
        return {}
    total_seed = sum(max(0.0, w) for w in seeds.values())
    if total_seed <= 0:
        return {}
    personal = {n: max(0.0, seeds.get(n, 0.0)) / total_seed for n in nodes}
    scores = dict(personal)

    out_sums = {n: sum(w for _, w in nbrs) for n, nbrs in adjacency.items()}
    for _ in range(iterations):
        next_scores = {n: (1.0 - alpha) * personal[n] for n in nodes}
        dangling = 0.0
        for u, score in scores.items():
            denom = out_sums.get(u, 0.0)
            if denom <= 0:
                dangling += score
                continue
            for v, weight in adjacency[u]:
                if v in next_scores:
                    next_scores[v] += alpha * score * (weight / denom)
        if dangling > 0:
            for n in nodes:
                next_scores[n] += alpha * dangling * personal[n]
        scores = next_scores
    return scores


def _extract_category(query: str) -> str | None:
    explicit = re.search(r"(?:考生类别|科类)\s*(?:为|[:：])\s*([^，。；?？\s]+)", query)
    if explicit:
        return explicit.group(1) if len(explicit.group(1)) <= 32 else None
    for cat in ("物理类", "历史类", "理科", "文科", "综合", "普通类"):
        if cat in query:
            return cat
    return None


def _extract_degree(query: str) -> str | None:
    if "专科" in query or "高职" in query:
        return "专科"
    if "本科" in query:
        return "本科"
    return None


def _extract_batch(query: str) -> str | None:
    explicit = re.search(r"批次\s*(?:为|[:：])\s*([^，。；?？。\s]+)", query)
    if explicit:
        return explicit[1][:40]
    matched = re.search(
        r"(?:国家专项计划|地方专项计划)?本科(?:提前批|[一二三]批|批)(?:[A-DＡ-Ｄ]段)?"
        r"|(?:专科|高职(?:[（(]专科[）)])?)(?:提前批|批)|普通类[一二]段",
        query,
    )
    return matched[0] if matched else None


def _extract_enrollment_type(query: str) -> str | None:
    explicit = re.search(r"招生类型\s*(?:为|[:：])\s*([^，。；?？\s]+)", query)
    if explicit:
        return explicit[1][:40]
    special = re.search(r"中外合作办学|民族预科|普通类(?![一二]段)", query)
    return special[0] if special else None


def _extract_score_bounds(query: str) -> tuple[float | None, float | None, float | None]:
    """提取分数或区间。分段表也存在低于100分的小数。"""
    number = r"(?<![\d.])(\d{1,3}(?:\.\d+)?)(?![\d.])"
    range_match = re.search(
        rf"{number}\s*分?\s*[-~～至到]\s*{number}\s*分",
        query,
    )
    if range_match:
        lo, hi = float(range_match.group(1)), float(range_match.group(2))
        if lo > hi:
            lo, hi = hi, lo
        if 0 <= lo <= hi <= 900:
            return None, lo, hi

    above = re.search(rf"{number}\s*分(?:以上|及以上)", query)
    if above:
        val = float(above.group(1))
        if 0 <= val <= 900:
            return None, val, None

    below = re.search(rf"{number}\s*分(?:以下|及以下|以内)", query)
    if below:
        val = float(below.group(1))
        if 0 <= val <= 900:
            return None, None, val

    exact = re.search(rf"{number}\s*分", query)
    if exact:
        val = float(exact.group(1))
        if 0 <= val <= 900:
            return val, None, None
    return None, None, None


def _extract_limit(query: str, default: int = 8) -> int:
    m = re.search(r"(?<!\d)(1[0-2]|[1-9])\s*(?:所|个|条|家)", query)
    if m:
        return max(1, min(12, int(m.group(1))))
    return default


def parse_graph_ir(query: str, entities: list[dict]) -> GraphQueryIR | None:
    """将自然语言 + 已链接实体确定性解析为受控 GraphQueryIR；不命中高级图意图则返回 None。"""
    normalized = normalize_province_names(query)
    universities = [e for e in entities if e["type"] == "University"]
    provinces = [e for e in entities if e["type"] == "Province"]
    prov_names = {p["name"] for p in provinces}
    # 过滤与直辖市省份同名的 City 节点（如“北京”“上海”），避免 u.city_id 过滤不到“北京海淀区”等具体区县。
    cities = [e for e in entities if e["type"] == "City" and e["name"] not in prov_names]
    major_concepts = [e for e in entities if e["type"] == "MajorConcept"]
    major_offerings = [e for e in entities if e["type"] == "MajorOffering"]
    majors = major_concepts + major_offerings
    disciplines = [e for e in entities if e["type"] in ("MainDiscipline", "SubDiscipline")]
    # 若专业概念与学科小类/大类同名（如“计算机类”）且问及学科或以“类”结尾，则优先按学科匹配，不叠加 AND 冲突。
    disc_names = {d["name"] for d in disciplines}
    if disciplines and majors and (majors[0]["name"] in disc_names or "学科" in normalized):
        majors = [m for m in majors if m["name"] not in disc_names]
    honors = extract_honors(normalized)
    unresolved = []
    if re.search(r"(?:不要|排除|不含|不包括|非|不是)\s*(?:985|211|双一流|公办|民办|本科|专科)", normalized):
        unresolved.append("可用的正向院校筛选条件")
    if len({item["name"] for item in majors}) > 1:
        unresolved.append("本次查询的一个专业全称")
    if len({item["name"] for item in disciplines}) > 1:
        unresolved.append("本次查询的一个学科名称")
    year_match = re.search(r"(201\d|202\d)", normalized)
    year = int(year_match.group(1)) if year_match else None
    category = _extract_category(normalized)
    degree = _extract_degree(normalized)
    score_exact, score_min, score_max = _extract_score_bounds(normalized)
    limit = _extract_limit(normalized, default=8)
    batch = _extract_batch(normalized)
    enrollment_type = _extract_enrollment_type(normalized.replace(batch, "") if batch else normalized)
    if category == enrollment_type == "普通类" and "招生类型" not in normalized:
        enrollment_type = None
    selected_major = majors[0] if majors else None
    major_concept_id = (
        selected_major["entity_id"] if selected_major and selected_major["type"] == "MajorConcept" else None
    )
    major_offering_id = (
        selected_major["entity_id"] if selected_major and selected_major["type"] == "MajorOffering" else None
    )
    score_scope = (
        "major"
        if re.search(r"专业(?:历史|录取)?(?:最低分|分数|成绩|分)", normalized)
        else "school"
        if re.search(r"(?:院校|高校|学校)(?:历史|录取)?(?:最低分|分数|成绩|分)", normalized)
        else None
    )
    source_province = next(
        (
            p
            for p in provinces
            if re.search(
                rf"生源(?:省份|地)?\s*(?:为|[:：])\s*{re.escape(p['name'])}|{re.escape(p['name'])}(?:省)?\s*(?:生源|考生)",
                normalized,
            )
        ),
        None,
    )
    target_province = next(
        (
            p
            for p in provinces
            if re.search(rf"(?:学校所在地|院校所在地)\s*(?:为|[:：])\s*{re.escape(p['name'])}", normalized)
        ),
        None,
    )
    # A location embedded in a known school or major name is not a filter.
    condition_text = normalized
    for item in universities + majors:
        condition_text = condition_text.replace(normalize_province_names(item["name"]), "")
    geographic_names = {item["name"] for item in provinces if item["name"] in condition_text}
    assigned_provinces = {p["name"] for p in (source_province, target_province) if p}
    extra_regions = (
        ["院校所在地与生源省份的对应关系"]
        if len(geographic_names) > 1 and geographic_names - assigned_provinces else []
    )

    # 1. 一分一段 + 同位次历史对照联动（必须带有具体分数或年份，裸问“查询北京一分一段表”保持原有引导边界）
    if "一分一段" in normalized or "同位次" in normalized or "对应位次" in normalized:
        source = source_province or (provinces[0] if len(provinces) == 1 and not target_province else None)
        return GraphQueryIR(
            operation="fractional_linkage",
            province_id=target_province["entity_id"] if target_province else None,
            province_name=target_province["name"] if target_province else None,
            score_province_id=source["entity_id"] if source else None,
            score_province_name=source["name"] if source else None,
            honors=honors,
            major_concept_id=major_concept_id,
            major_offering_id=major_offering_id,
            major_name=selected_major["name"] if selected_major else None,
            year=year,
            category=category,
            degree=degree,
            batch=batch,
            enrollment_type=enrollment_type,
            score_exact=score_exact,
            rank_linkage=any(word in normalized for word in ("同位次", "附近高校", "联动")),
            limit=limit,
            unresolved_conditions=unresolved + extra_regions,
            reason="查询同口径历史分段与位次",
        )

    # 2. 跨校图集合运算对比（共同学科/差异学科/共同专业/图谱对比）
    if len(universities) >= 2 and any(
        w in normalized
        for w in ("共同", "相同", "共有", "交集", "差异", "独有", "不同", "学科对比", "专业对比", "图谱对比")
    ) and any(w in normalized for w in ("学科", "专业", "图谱", "课程")):
        # Set operations here describe the catalogue. Other requested dimensions stay with text/record retrieval.
        pure_set_question = not re.search(r"校史|办学|简介|定位|历史沿革|分数|位次|录取|[在所]哪|校址|城市|课程", normalized)
        if not pure_set_question:
            return None
        return GraphQueryIR(
            operation="set_compare",
            university_ids=[u["entity_id"] for u in universities[:4]],
            university_names=[u["name"] for u in universities[:4]],
            score_province_id=provinces[0]["entity_id"] if provinces else None,
            score_province_name=provinces[0]["name"] if provinces else None,
            year=year,
            category=category,
            limit=limit,
            reason="跨校图谱集合交集与差异推理",
        )

    # 3. 宏观社区统计 / 聚合概览（按省/学科/专业/层次统计分布）
    if not universities and any(
        w in normalized
        for w in ("分布", "统计", "有多少所", "共有多少", "数量", "概览", "汇总", "盘点", "排名各省")
    ):
        if provinces or disciplines or majors or honors:
            return GraphQueryIR(
                operation="aggregate_summary",
                province_id=provinces[0]["entity_id"] if provinces else None,
                province_name=provinces[0]["name"] if provinces else None,
                honors=honors,
                major_concept_id=majors[0]["entity_id"]
                if majors and majors[0]["type"] == "MajorConcept"
                else None,
                major_name=majors[0]["name"] if majors else None,
                discipline_id=disciplines[0]["entity_id"] if disciplines else None,
                discipline_name=disciplines[0]["name"] if disciplines else None,
                limit=limit,
                unresolved_conditions=unresolved + extra_regions,
                reason="图谱社区宏观聚合统计",
            )

    # 4. 特定高校 + 特定专业的历史专业录取分查询（66.6万 MajorScoreRecord）
    if (
        len(universities) == 1
        and majors
        and score_scope != "school"
        and any(
            w in normalized
            for w in ("专业分数", "专业录取", "专业最低分", "专业位次", "分数", "最低分", "录取线")
        )
    ):
        # 生源省优先取明确口径。院校名称带省名时，不能把办学地点当成报考省份。
        admission_text = normalized.replace(normalize_province_names(universities[0]["name"]), "")
        mentioned = [province for province in provinces if province["name"] in admission_text]
        province = source_province or (mentioned[0] if len(mentioned) == 1 else None)
        return GraphQueryIR(
            operation="major_score_lookup",
            university_ids=[universities[0]["entity_id"]],
            university_names=[universities[0]["name"]],
            major_concept_id=major_concept_id,
            major_offering_id=major_offering_id,
            major_name=majors[0]["name"],
            score_province_id=province["entity_id"] if province else None,
            score_province_name=province["name"] if province else None,
            year=year,
            category=category,
            batch=batch,
            enrollment_type=enrollment_type,
            score_min=score_min,
            score_max=score_max,
            score_exact=score_exact,
            limit=limit,
            unresolved_conditions=unresolved + extra_regions,
            reason="高校专业级历史录取记录查询",
        )

    # 5. 多跳条件选校筛选（跨 地区 / 层次 / 专业 / 学科 / 历史分数段 多跳联合过滤）
    scored = any(value is not None for value in (score_exact, score_min, score_max))
    constraint_dimensions = sum(
        [
            bool(provinces or cities),
            bool(honors),
            bool(majors),
            bool(disciplines),
            scored,
        ]
    )
    if (
        not universities
        and constraint_dimensions >= 2
        and any(
            w in normalized
            for w in ("哪些", "有哪些", "筛选", "推荐", "找", "列出", "符合", "高校", "大学", "学校")
        )
    ):
        # 生源地和院校所在地独立解析。录取条件可用显式标签，避免将同一省份套到两处。
        school_prov = target_province
        if school_prov is None and len(provinces) == 1 and source_province is None:
            school_prov = provinces[0]
        if score_scope is None and not majors and scored:
            score_scope = "school"
        return GraphQueryIR(
            operation="multi_hop_filter",
            province_id=school_prov["entity_id"] if school_prov else None,
            province_name=school_prov["name"] if school_prov else None,
            city_id=cities[0]["entity_id"] if cities else None,
            city_name=cities[0]["name"] if cities else None,
            honors=honors,
            major_concept_id=major_concept_id,
            major_offering_id=major_offering_id,
            major_name=selected_major["name"] if selected_major else None,
            discipline_id=disciplines[0]["entity_id"] if disciplines else None,
            discipline_name=disciplines[0]["name"] if disciplines else None,
            score_province_id=source_province["entity_id"] if scored and source_province else None,
            score_province_name=source_province["name"] if scored and source_province else None,
            year=year,
            category=category,
            batch=batch,
            enrollment_type=enrollment_type,
            score_scope=score_scope if scored else None,
            score_min=score_min if score_min is not None else score_exact,
            score_max=score_max if score_max is not None else score_exact,
            limit=limit,
            unresolved_conditions=unresolved + extra_regions + (
                ["可用的单一城市条件"] if len({item["name"] for item in cities}) > 1 else []
            ),
            reason="多跳图谱联合约束筛选",
        )

    return None


class GraphReasoningEngine:
    """将 GraphQueryIR 编译执行为白名单 Cypher，并构建 PPR 子图与可追溯证据。"""

    def __init__(self, repo, data_version: str, channels=None, search_timeout: float = 5):
        self.repo = repo
        self.data_version = data_version
        self.channels = channels
        self.search_timeout = search_timeout

    async def execute_ir(self, ir: GraphQueryIR) -> tuple[list[Evidence], dict, dict]:
        missing = ir.missing_conditions()
        if missing:
            return [], empty_subgraph(), {"operation": ir.operation, "missing_conditions": missing}
        async with asyncio.timeout(10):
            if ir.operation == "multi_hop_filter":
                return await self._exec_multi_hop_filter(ir)
            if ir.operation == "set_compare":
                return await self._exec_set_compare(ir)
            if ir.operation == "aggregate_summary":
                return await self._exec_aggregate_summary(ir)
            if ir.operation == "fractional_linkage":
                return await self._exec_fractional_linkage(ir)
            if ir.operation == "major_score_lookup":
                return await self._exec_major_score_lookup(ir)
        return [], empty_subgraph(), {}

    async def _exec_multi_hop_filter(self, ir: GraphQueryIR) -> tuple[list[Evidence], dict, dict]:
        sg = SubgraphAccumulator()
        has_score = ir.score_min is not None or ir.score_max is not None
        # 白名单参数化多跳 Cypher：高校 → 省市 / 荣誉标签 / 专业开设 / 学科 / 历史分数记录
        query = """
        MATCH (u:University)
        WHERE ($province_id IS NULL OR u.province_id = $province_id)
          AND ($city_id IS NULL OR u.city_id = $city_id)
          AND (size($honors) = 0 OR all(h IN $honors WHERE h IN coalesce(u.honor_tags, [])))
          AND ($discipline_id IS NULL OR EXISTS {
                MATCH (u)-[:HAS_DISCIPLINE]->(d:Discipline {entity_id: $discipline_id})
              } OR EXISTS {
                MATCH (u)-[:OFFERS]->(:MajorOffering)-[:BELONGS_TO*1..2]->(d:Discipline {entity_id: $discipline_id})
              })
        """
        # 同一个开设实例用于专业筛选和专业分匹配，避免跨专业取到院校分或另一专业的分数。
        query += """
        OPTIONAL MATCH (u)-[:OFFERS]->(m:MajorOffering)
        WHERE m.entity_id = $offering_id
           OR ($major_id IS NOT NULL AND EXISTS {
                MATCH (m)-[:INSTANCE_OF]->(concept:MajorConcept)
                WHERE concept.entity_id = $major_id OR concept.name = $major_name
           })
        WITH u, m
        WHERE ($major_id IS NULL AND $offering_id IS NULL) OR m IS NOT NULL
        OPTIONAL MATCH (m)-[:INSTANCE_OF]->(matched_concept:MajorConcept)
        WHERE $major_id IS NOT NULL AND (matched_concept.entity_id = $major_id OR matched_concept.name = $major_name)
        """
        if has_score:
            query += (
                "MATCH (m)-[:HAS_MAJOR_SCORE]->(s:MajorScoreRecord) "
                if ir.score_scope == "major"
                else "MATCH (s:ScoreRecord {university_id: u.entity_id}) "
            )
            query += """
            WHERE s.score IS NOT NULL
              AND ($score_province_id IS NULL OR s.province_id = $score_province_id)
              AND ($year IS NULL OR s.year = $year)
              AND ($category IS NULL OR s.category = $category)
              AND ($batch IS NULL OR s.batch = $batch)
              AND ($enrollment_type IS NULL OR s.enrollment_type = $enrollment_type)
              AND ($score_min IS NULL OR s.score >= $score_min)
              AND ($score_max IS NULL OR s.score <= $score_max)
            WITH u, m, matched_concept, s ORDER BY s.score DESC, s.record_id, m.entity_id
            WITH u, collect({
                score: s{.record_id,.year,.category,.batch,.enrollment_type,.score,.rank,.province_id,.source_record_id},
                offering: m{.entity_id,.name,.source_record_id,concept_id:matched_concept.entity_id}
            })[0] AS match
            WITH u, match.score AS top_score, [match.offering] AS matched_majors
            """
        else:
            query += "WITH u, null AS top_score, collect(DISTINCT m{.entity_id,.name,.source_record_id,concept_id:matched_concept.entity_id})[..2] AS matched_majors "

        query += """
        RETURN u.entity_id AS entity_id, u.name AS name, u.province_id AS province_id,
               u.province_name AS province_name, u.city_id AS city_id, u.city_name AS city_name,
               coalesce(u.honor_tags, []) AS honor_tags, u.source_record_id AS source_record_id,
               top_score, matched_majors
        ORDER BY CASE WHEN top_score IS NULL THEN 0 ELSE -top_score.score END, u.normalized_name
        LIMIT $limit
        """
        params = {
            "province_id": ir.province_id,
            "city_id": ir.city_id,
            "honors": ir.honors,
            "major_id": ir.major_concept_id,
            "major_name": ir.major_name,
            "offering_id": ir.major_offering_id,
            "discipline_id": ir.discipline_id,
            "score_province_id": ir.score_province_id,
            "year": ir.year,
            "category": ir.category,
            "batch": ir.batch,
            "enrollment_type": ir.enrollment_type,
            "score_min": ir.score_min,
            "score_max": ir.score_max,
            "limit": ir.limit,
        }
        rows = await self.repo._read(query, params)

        if ir.province_id:
            sg.add_node(ir.province_id, ir.province_name or "省份", "Province", role="seed")
        if ir.discipline_id:
            sg.add_node(ir.discipline_id, ir.discipline_name or "学科", "Discipline", role="seed")

        evidence: list[Evidence] = []
        for row in rows:
            uid = row["entity_id"]
            sources = [SourceRecord(role="school", record_id=uid, source_record_id=row.get("source_record_id"))]
            sg.add_node(uid, row["name"], "University", role="matched")
            if row.get("province_id"):
                sg.add_node(
                    row["province_id"], row.get("province_name") or "省份", "Province", role="context"
                )
                sg.add_edge(uid, row["province_id"], "LOCATED_IN")
            matched_majors = [m for m in row.get("matched_majors") or [] if m]
            for m in matched_majors:
                sources.append(SourceRecord(role="offering", record_id=m["entity_id"], source_record_id=m.get("source_record_id")))
                sg.add_node(m["entity_id"], m["name"], "MajorOffering", role="context")
                sg.add_edge(uid, m["entity_id"], "OFFERS")
                if m.get("concept_id"):
                    sg.add_node(m["concept_id"], ir.major_name or m["name"], "MajorConcept", role="seed")
                    sg.add_edge(m["entity_id"], m["concept_id"], "INSTANCE_OF")
            ts = row.get("top_score")
            if ts:
                sources.append(SourceRecord(role="historical_score", record_id=ts["record_id"], source_record_id=ts.get("source_record_id")))
                sid = f"score-node-{ts['record_id']}"
                sg.add_node(
                    sid,
                    f"{ts['year']} {ts['category']} {ts['score']}分",
                    "MajorScoreRecord" if ir.score_scope == "major" else "ScoreRecord",
                    role="context",
                )
                if ir.score_scope == "major" and matched_majors:
                    sg.add_edge(matched_majors[0]["entity_id"], sid, "HAS_MAJOR_SCORE")
                else:
                    sg.add_edge(uid, sid, "HAS_SCORE")

            payload = {
                "name": row["name"],
                "province_name": row.get("province_name"),
                "city_name": row.get("city_name"),
                "honor_tags": [
                    h
                    for h in row.get("honor_tags", [])
                    if h in ("985工程", "211工程", "双一流", "公办", "民办", "普通本科", "专科（高职）")
                ][:5],
                "matched_majors": [m["name"] for m in matched_majors],
                "matched_offerings": matched_majors,
            }
            if ts:
                payload["historical_score"] = {
                    "record_id": ts["record_id"],
                    "source_record_id": ts.get("source_record_id"),
                    "scope": ir.score_scope,
                    "province_id": ts["province_id"],
                    "year": ts["year"],
                    "province_name": ir.score_province_name,
                    "category": ts["category"],
                    "batch": ts["batch"],
                    "enrollment_type": ts.get("enrollment_type"),
                    "score": ts["score"],
                    "rank": ts["rank"],
                }
            ev_id = _stable_id("mhop", {"version": self.data_version, "uid": uid, "payload": payload})
            evidence.append(
                Evidence(
                    evidence_id=ev_id,
                    entity_id=uid,
                    entity_type="University",
                    title=row["name"],
                    text=json.dumps(payload, ensure_ascii=False),
                    source_record_id=row.get("source_record_id") or f"{self.data_version}:multi_hop:{uid}",
                    field_path="multi_hop_filter",
                    data_version=self.data_version,
                    source_kind="graph",
                    source_records=sources,
                )
            )
        meta = {"matched_count": len(rows), "operation": ir.operation, "hops": [
            {"step": name, "status": "matched" if evidence else "no_match", "evidence_ids": [e.evidence_id for e in evidence]}
            for name, required in (
                ("school_constraints", True),
                ("school_to_offering", ir.major_concept_id or ir.major_offering_id),
                ("discipline_path", ir.discipline_id),
                ("same_scope_score", has_score),
            ) if required
        ]}
        if not evidence:
            meta["message"] = "当前历史资料没有同时满足这些条件的记录。可调整筛选条件后重试。"
        return evidence, sg.to_dict(), meta

    async def _exec_set_compare(self, ir: GraphQueryIR) -> tuple[list[Evidence], dict, dict]:
        sg = SubgraphAccumulator()
        uids = ir.university_ids[:4]
        if len(uids) < 2:
            return [], empty_subgraph(), {}

        rows = await self.repo._read(
            """
            MATCH (u:University) WHERE u.entity_id IN $uids
            OPTIONAL MATCH (u)-[:HAS_DISCIPLINE]->(d:Discipline)
            WITH u, collect(DISTINCT d{.entity_id,.name,.type}) AS disciplines
            OPTIONAL MATCH (u)-[:OFFERS]->(:MajorOffering)-[:INSTANCE_OF]->(m:MajorConcept)
            WITH u, disciplines, collect(DISTINCT m{.entity_id,.name}) AS majors
            RETURN u.entity_id AS entity_id, u.name AS name, u.province_name AS province_name,
                   u.source_record_id AS source_record_id,
                   u.city_name AS city_name, coalesce(u.honor_tags, []) AS honor_tags,
                   disciplines, majors
            """,
            {"uids": uids},
        )
        by_id = {r["entity_id"]: r for r in rows}
        ordered = [by_id[u] for u in uids if u in by_id]
        if len(ordered) != len(uids):
            return [], empty_subgraph(), {
                "operation": ir.operation, "missing_entity_ids": [uid for uid in uids if uid not in by_id],
                "message": "部分高校在当前图谱快照中缺少可核对记录，无法计算完整的集合对比。",
            }

        for u in ordered:
            sg.add_node(u["entity_id"], u["name"], "University", role="seed")

        disc_sets = [{d["entity_id"]: d for d in u["disciplines"] if d.get("entity_id")} for u in ordered]
        major_sets = [{m["entity_id"]: m for m in u["majors"] if m.get("entity_id")} for u in ordered]

        common_disc_ids = set.intersection(*(set(s.keys()) for s in disc_sets)) if disc_sets else set()
        common_major_ids = set.intersection(*(set(s.keys()) for s in major_sets)) if major_sets else set()

        common_discs = sorted((disc_sets[0][i] for i in common_disc_ids), key=lambda x: x["name"])
        common_majors = sorted((major_sets[0][i] for i in common_major_ids), key=lambda x: x["name"])

        for d in common_discs[:10]:
            sg.add_node(d["entity_id"], d["name"], d.get("type") or "Discipline", role="shared")
            for u in ordered:
                sg.add_edge(u["entity_id"], d["entity_id"], "COMMON_DISCIPLINE")
        for m in common_majors[:8]:
            sg.add_node(m["entity_id"], m["name"], "MajorConcept", role="shared")
            for u in ordered:
                sg.add_edge(u["entity_id"], m["entity_id"], "COMMON_MAJOR")

        unique_summary: dict[str, dict] = {}
        for idx, u in enumerate(ordered):
            other_discs = set().union(*(set(s.keys()) for j, s in enumerate(disc_sets) if j != idx))
            other_majors = set().union(*(set(s.keys()) for j, s in enumerate(major_sets) if j != idx))
            u_discs = sorted(
                (disc_sets[idx][i] for i in (set(disc_sets[idx].keys()) - other_discs)),
                key=lambda x: x["name"],
            )
            u_majors = sorted(
                (major_sets[idx][i] for i in (set(major_sets[idx].keys()) - other_majors)),
                key=lambda x: x["name"],
            )
            for d in u_discs[:5]:
                sg.add_node(d["entity_id"], d["name"], d.get("type") or "Discipline", role="unique")
                sg.add_edge(u["entity_id"], d["entity_id"], "HAS_DISCIPLINE")
            for m in u_majors[:4]:
                sg.add_node(m["entity_id"], m["name"], "MajorConcept", role="unique")
                sg.add_edge(u["entity_id"], m["entity_id"], "OFFERS")
            unique_summary[u["name"]] = {
                "province": u.get("province_name"),
                "city": u.get("city_name"),
                "honors": [
                    h
                    for h in u.get("honor_tags", [])
                    if h in ("985工程", "211工程", "双一流", "综合类", "理工类", "师范类", "财经类", "医药类")
                ][:5],
                "total_disciplines": len(disc_sets[idx]),
                "unique_disciplines_sample": [d["name"] for d in u_discs[:8]],
                "total_majors": len(major_sets[idx]),
                "unique_majors_sample": [m["name"] for m in u_majors[:8]],
            }

        compare_payload = {
            "schools": [u["name"] for u in ordered],
            "common_discipline_count": len(common_discs),
            "common_disciplines_sample": [d["name"] for d in common_discs[:12]],
            "common_major_count": len(common_majors),
            "common_majors_sample": [m["name"] for m in common_majors[:12]],
            "per_school": unique_summary,
        }
        ev = Evidence(
            evidence_id=_stable_id("gcmp", {"version": self.data_version, "uids": uids, "payload": compare_payload}),
            entity_id=ordered[0]["entity_id"],
            entity_type="University",
            title=" vs ".join(u["name"] for u in ordered) + "（图谱集合对比）",
            text=json.dumps(compare_payload, ensure_ascii=False),
            source_record_id=f"{self.data_version}:set_compare:{','.join(uids)}",
            field_path="graph_set_compare",
            data_version=self.data_version,
            source_kind="graph",
            source_records=[
                SourceRecord(role="school", record_id=u["entity_id"], source_record_id=u.get("source_record_id"))
                for u in ordered
            ],
        )
        return (
            [ev],
            sg.to_dict(),
            {
                "common_disciplines": len(common_discs),
                "common_majors": len(common_majors),
                "operation": ir.operation,
            },
        )

    async def _exec_aggregate_summary(self, ir: GraphQueryIR) -> tuple[list[Evidence], dict, dict]:
        sg = SubgraphAccumulator()
        if ir.province_id and not ir.major_concept_id and not ir.discipline_id:
            # 省级高校社区画像汇总
            stats = await self.repo._read(
                """
                MATCH (u:University {province_id: $pid})
                WITH count(u) AS total, collect(u) AS schools
                UNWIND schools AS s
                OPTIONAL MATCH (s)-[:HAS_DISCIPLINE]->(d:Discipline)
                WITH total, schools, d.name AS dname, count(DISTINCT s) AS dcnt
                ORDER BY dcnt DESC
                WITH total, schools, collect(CASE WHEN dname IS NOT NULL THEN {name: dname, count: dcnt} END)[..8] AS top_disciplines
                UNWIND schools AS s
                UNWIND coalesce(s.honor_tags, []) AS tag
                WITH total, top_disciplines, tag, count(*) AS tcnt
                WHERE tag IN ['985工程','211工程','双一流','公办','民办','普通本科','专科（高职）','理工类','综合类','师范类','医药类','财经类']
                RETURN total, top_disciplines, collect({tag: tag, count: tcnt}) AS honor_breakdown
                """,
                {"pid": ir.province_id},
            )
            city_rows = await self.repo._read(
                """
                MATCH (u:University {province_id: $pid})
                WHERE u.city_name IS NOT NULL
                RETURN u.city_id AS id, u.city_name AS name, count(u) AS cnt
                ORDER BY cnt DESC, name LIMIT 8
                """,
                {"pid": ir.province_id},
            )
            row = stats[0] if stats else {"total": 0, "top_disciplines": [], "honor_breakdown": []}
            sg.add_node(ir.province_id, ir.province_name or "省份", "Province", role="seed")
            for c in city_rows:
                if c.get("id"):
                    sg.add_node(c["id"], f"{c['name']}({c['cnt']}所)", "City", role="matched")
                    sg.add_edge(c["id"], ir.province_id, "BELONGS_TO")
            payload = {
                "scope": f"{ir.province_name}高校图谱社区汇总",
                "total_universities": row["total"],
                "honor_breakdown": sorted(row["honor_breakdown"], key=lambda x: -x["count"]),
                "top_cities": [{"city": c["name"], "count": c["cnt"]} for c in city_rows],
                "top_disciplines": [d for d in row["top_disciplines"] if d],
            }
            ev = Evidence(
                evidence_id=_stable_id("comm", {"province": ir.province_id}),
                entity_id=ir.province_id,
                entity_type="Province",
                title=f"{ir.province_name}高校与学科分布统计",
                text=json.dumps(payload, ensure_ascii=False),
                source_record_id=f"{self.data_version}:community:province:{ir.province_id}",
                field_path="community_summary",
                data_version=self.data_version,
                source_kind="graph",
            )
            return [ev], sg.to_dict(), {"operation": ir.operation, "total": row["total"]}

        if ir.major_concept_id or ir.discipline_id:
            # 学科或专业概念在全国各省的开设分布聚合
            target_id = ir.major_concept_id or ir.discipline_id
            target_name = ir.major_name or ir.discipline_name or "学科/专业"
            target_type = "MajorConcept" if ir.major_concept_id else "Discipline"
            if ir.major_concept_id:
                # 合并同名专业概念（如本/专科同名节点），统计该专业在全国已导入高校中的完整覆盖。
                cypher = """
                MATCH (u:University)-[:OFFERS]->(:MajorOffering)-[:INSTANCE_OF]->(m:MajorConcept)
                WHERE (m.entity_id = $tid OR ($mname IS NOT NULL AND m.name = $mname))
                  AND ($pid IS NULL OR u.province_id = $pid)
                  AND (size($honors) = 0 OR all(h IN $honors WHERE h IN coalesce(u.honor_tags, [])))
                WITH DISTINCT u
                RETURN u.province_id AS pid, u.province_name AS pname, count(u) AS cnt,
                       collect(u{.entity_id,.name})[..3] AS sample_schools
                ORDER BY cnt DESC LIMIT 10
                """
            else:
                cypher = """
                MATCH (u:University)
                WHERE (EXISTS { MATCH (u)-[:HAS_DISCIPLINE]->(:Discipline {entity_id: $tid}) }
                   OR EXISTS { MATCH (u)-[:OFFERS]->(:MajorOffering)-[:BELONGS_TO*1..2]->(:Discipline {entity_id: $tid}) })
                  AND ($pid IS NULL OR u.province_id = $pid)
                  AND (size($honors) = 0 OR all(h IN $honors WHERE h IN coalesce(u.honor_tags, [])))
                WITH DISTINCT u
                RETURN u.province_id AS pid, u.province_name AS pname, count(u) AS cnt,
                       collect(u{.entity_id,.name})[..3] AS sample_schools
                ORDER BY cnt DESC LIMIT 10
                """
            rows = await self.repo._read(
                cypher,
                {"tid": target_id, "mname": ir.major_name, "pid": ir.province_id, "honors": ir.honors},
            )
            sg.add_node(target_id, target_name, target_type, role="seed")
            total = sum(r["cnt"] for r in rows)
            for r in rows[:8]:
                if r.get("pid"):
                    sg.add_node(r["pid"], f"{r['pname']}({r['cnt']}所)", "Province", role="matched")
                    sg.add_edge(r["pid"], target_id, "COMMUNITY_STAT")
                    for s in (r.get("sample_schools") or [])[:1]:
                        sg.add_node(s["entity_id"], s["name"], "University", role="context")
                        sg.add_edge(
                            s["entity_id"], target_id, "OFFERS" if ir.major_concept_id else "HAS_DISCIPLINE"
                        )
            payload = {
                "scope": f"{target_name}已导入高校分布汇总",
                "filters": {"province": ir.province_name, "honors": ir.honors},
                "top_provinces_total": total,
                "by_province": [
                    {
                        "province": r["pname"],
                        "count": r["cnt"],
                        "samples": [s["name"] for s in r["sample_schools"]],
                    }
                    for r in rows
                ],
            }
            ev = Evidence(
                evidence_id=_stable_id(
                    "comm", {"tid": target_id, "pid": ir.province_id, "honors": ir.honors}
                ),
                entity_id=target_id,
                entity_type=target_type,
                title=f"{target_name}高校开设分布统计",
                text=json.dumps(payload, ensure_ascii=False),
                source_record_id=f"{self.data_version}:community:{target_type}:{target_id}",
                field_path="community_summary",
                data_version=self.data_version,
                source_kind="graph",
            )
            return [ev], sg.to_dict(), {"operation": ir.operation, "total": total}

        # 全国荣誉层次分布汇总（如“双一流高校各省分布”）
        rows = await self.repo._read(
            """
            MATCH (u:University)
            WHERE all(h IN $honors WHERE h IN coalesce(u.honor_tags, []))
            RETURN u.province_id AS pid, u.province_name AS pname, count(u) AS cnt,
                   collect(u{.entity_id,.name})[..3] AS sample_schools
            ORDER BY cnt DESC LIMIT 12
            """,
            {"honors": ir.honors},
        )
        root_id = "honor-" + "-".join(ir.honors)
        root_name = "/".join(ir.honors) or "全国高校"
        sg.add_node(root_id, root_name, "Discipline", role="seed")
        for r in rows[:10]:
            if r.get("pid"):
                sg.add_node(r["pid"], f"{r['pname']}({r['cnt']}所)", "Province", role="matched")
                sg.add_edge(r["pid"], root_id, "COMMUNITY_STAT")
        payload = {
            "scope": f"{root_name}全国各省分布统计",
            "total_in_top_provinces": sum(r["cnt"] for r in rows),
            "by_province": [
                {
                    "province": r["pname"],
                    "count": r["cnt"],
                    "samples": [s["name"] for s in r["sample_schools"]],
                }
                for r in rows
            ],
        }
        ev = Evidence(
            evidence_id=_stable_id("comm", {"honors": ir.honors}),
            entity_id=root_id,
            entity_type="Province",
            title=f"{root_name}各省分布汇总",
            text=json.dumps(payload, ensure_ascii=False),
            source_record_id=f"{self.data_version}:community:honor:{root_name}",
            field_path="community_summary",
            data_version=self.data_version,
            source_kind="graph",
        )
        return [ev], sg.to_dict(), {"operation": ir.operation}

    async def _exec_fractional_linkage(self, ir: GraphQueryIR) -> tuple[list[Evidence], dict, dict]:
        """一分一段历史位次换算 + 同位次区间历史高校录取记录图谱联动（严禁预测录取概率）。"""
        sg = SubgraphAccumulator()
        tables = await self.repo._read(
            """
            MATCH (t:FractionalTable)-[:FOR_PROVINCE]->(p:Province {entity_id: $pid})
            WHERE t.year = $year AND t.category = $category AND t.degree = $degree
            RETURN properties(t) AS item, p.name AS province_name
            ORDER BY t.year DESC, CASE WHEN t.degree = '本科' THEN 0 ELSE 1 END, t.row_count DESC
            LIMIT 1
            """,
            {"pid": ir.score_province_id, "year": ir.year, "category": ir.category, "degree": ir.degree},
        )
        if not tables:
            available = await self.repo._read(
                """
                MATCH (t:FractionalTable)-[:FOR_PROVINCE]->(p:Province {entity_id: $pid})
                WHERE t.year = $year
                RETURN DISTINCT t.category AS category, t.degree AS degree
                ORDER BY category, degree LIMIT 8
                """,
                {"pid": ir.score_province_id, "year": ir.year},
            )
            choices = "、".join(f"{item['category']}／{item['degree']}" for item in available)
            return (
                [],
                empty_subgraph(),
                {
                    "operation": ir.operation,
                    "found": False,
                    "hops": [{"step": "fractional_table", "status": "no_match"},
                             {"step": "related_scores", "status": "skipped_missing_table"}],
                    "available_tables": available,
                    "message": "该省该年没有符合所选考生类别与层次的一分一段表。"
                    + (f"可用口径包括 {choices}。" if choices else "该年缺少可用历史分段表。"),
                },
            )

        table = tables[0]["item"]
        province_name = tables[0]["province_name"]
        table_id = table["table_id"]
        rows = bands(json.loads(table["detail_json"]))
        score = ir.score_exact
        matched_band = next(
            (
                r
                for r in rows
                if score is not None
                and r["score_low"] is not None
                and r["score_low"] <= score <= r["score_high"]
            ),
            None,
        )

        if not matched_band:
            return (
                [],
                empty_subgraph(),
                {
                    "operation": ir.operation,
                    "found": False,
                    "hops": [{"step": "score_band", "status": "no_match"},
                             {"step": "related_scores", "status": "skipped_missing_band"}],
                    "message": f"所选历史表没有覆盖 {score:g} 分的分段，无法核对该分数的历史位次。",
                },
            )

        sg.add_node(
            table_id,
            f"{province_name}{table['year']}{table['category']}一分一段",
            "FractionalTable",
            role="seed",
        )
        sg.add_node(ir.score_province_id, province_name, "Province", role="context")
        sg.add_edge(table_id, ir.score_province_id, "FOR_PROVINCE")

        band_payload = {
            "table_id": table_id,
            "province_name": province_name,
            "year": table["year"],
            "category": table["category"],
            "degree": table["degree"],
            "query_score": score,
            "score_band": matched_band["score_label"],
            "same_score_count": matched_band["count"],
            "cumulative_rank": matched_band["cumulative"],
            "rank_range": matched_band.get("rank_range"),
            "notice": "累计人数为所选历史分段的累计值。区间分段内各分值对应的具体位次以原表为准。",
        }
        evidence = [
            Evidence(
                evidence_id=_stable_id("frac", {"table_id": table_id, "band": matched_band["score_label"], "version": self.data_version}),
                entity_id=ir.score_province_id,
                entity_type="Province",
                title=f"{province_name} {table['year']}年 {table['category']}({table['degree']}) 一分一段",
                text=json.dumps(band_payload, ensure_ascii=False),
                source_record_id=table.get("source_record_id")
                or f"{self.data_version}:fractional:{table_id}",
                field_path="fractional",
                data_version=self.data_version,
                source_kind="structured",
            )
        ]

        # 基于历史累计位次（或分数段）在图谱中联动查询同年份同生源地附近的历史高校录取记录
        cum_rank = matched_band.get("cumulative")
        rank_window = None
        linkage_run = None
        linkage_status = "skipped_not_requested" if not ir.rank_linkage else "skipped_missing_rank"
        if ir.rank_linkage and cum_rank is not None and cum_rank > 0:
            r_low = max(1, int(cum_rank * 0.85))
            r_high = int(cum_rank * 1.15)
            rank_window = {"min": r_low, "max": r_high, "center": cum_rank}
            async def fetch_linked():
                return await self.repo._read(
                    """
                    MATCH (s:ScoreRecord {province_id: $pid, year: $year})
                    WHERE s.rank IS NOT NULL AND s.rank >= $r_low AND s.rank <= $r_high
                          AND s.category = $category
                      AND (($degree = '本科' AND s.batch CONTAINS '本科')
                        OR ($degree = '专科' AND (s.batch CONTAINS '专科' OR s.batch CONTAINS '高职')))
                      AND ($batch IS NULL OR s.batch = $batch)
                      AND ($enrollment_type IS NULL OR s.enrollment_type = $enrollment_type)
                    MATCH (u:University {entity_id: s.university_id})
                    WHERE ($target_pid IS NULL OR u.province_id = $target_pid)
                      AND (size($honors) = 0 OR all(h IN $honors WHERE h IN coalesce(u.honor_tags, [])))
                      AND (($major_id IS NULL AND $offering_id IS NULL) OR EXISTS {
                            MATCH (u)-[:OFFERS]->(m:MajorOffering)
                            WHERE m.entity_id = $offering_id OR EXISTS {
                                 MATCH (m)-[:INSTANCE_OF]->(concept:MajorConcept)
                                 WHERE $major_id IS NOT NULL AND (concept.entity_id = $major_id OR concept.name = $major_name)
                            }
                          })
                    WITH u, s, abs(s.rank - $target_rank) AS diff
                    ORDER BY diff ASC, u.normalized_name ASC
                    WITH u, collect(s{.record_id,.year,.category,.batch,.enrollment_type,.score,.rank,.low_score_raw,.source_record_id})[0] AS rec, min(diff) AS best_diff
                    ORDER BY best_diff ASC
                    LIMIT $limit
                    RETURN u.entity_id AS uid, u.name AS uname, u.province_name AS upname,
                           coalesce(u.honor_tags, []) AS honors, rec
                    """,
                    {
                        "pid": ir.score_province_id,
                        "year": table["year"],
                        "r_low": r_low,
                        "r_high": r_high,
                        "target_rank": cum_rank,
                        "category": table["category"],
                        "degree": table["degree"],
                        "batch": ir.batch,
                        "enrollment_type": ir.enrollment_type,
                        "target_pid": ir.province_id,
                        "honors": ir.honors,
                        "major_id": ir.major_concept_id,
                        "major_name": ir.major_name,
                        "offering_id": ir.major_offering_id,
                        "limit": min(6, ir.limit),
                    },
                )
            if self.channels is None:
                linked = await fetch_linked()
            else:
                linked, linkage_run = await self.channels.run("rank_linkage", fetch_linked, self.search_timeout)
            if linkage_run and linkage_run["status"] in UNAVAILABLE:
                linkage_status = "unavailable"
            else:
                linkage_status = "matched" if linked else "no_match"
            linked = linked or []
            for row in linked:
                rec = row["rec"]
                sg.add_node(row["uid"], row["uname"], "University", role="matched")
                sg.add_edge(table_id, row["uid"], "RANK_NEAR")
                rec_payload = {
                    "university_name": row["uname"],
                    "school_province": row["upname"],
                    "province_name": province_name,
                    "score_scope": "school",
                    "rank_window": rank_window,
                    **rec,
                }
                evidence.append(
                    Evidence(
                        evidence_id="score-" + rec["record_id"],
                        entity_id=row["uid"],
                        entity_type="University",
                        title=row["uname"],
                        text=json.dumps(rec_payload, ensure_ascii=False),
                        source_record_id=rec.get("source_record_id") or rec["record_id"],
                        field_path="lowScore",
                        data_version=self.data_version,
                        source_kind="structured",
                    )
                )
        message = None
        if linkage_status == "unavailable":
            message = "已核对一分一段历史位次，附近位次的院校查询暂时不可用。"
        elif ir.rank_linkage and rank_window is None:
            message = "此分段缺少可用的累计位次，无法查询附近历史院校。"
        elif rank_window:
            message = (
                f"使用同年、同生源地、同类别且能从批次确认同层次的记录，"
                f"在 {rank_window['min']}–{rank_window['max']} 位次范围内筛选。"
            )
            if linkage_status == "no_match":
                message += "历史库中未找到符合口径的院校记录。"
        return (
            evidence,
            sg.to_dict(),
            {
                "operation": ir.operation,
                "table_id": table_id,
                "year": table["year"],
                "cumulative_rank": cum_rank,
                "linked_schools": len(evidence) - 1,
                "rank_window": rank_window,
                "exact_match": True,
                "message": message,
                "rank_linkage_run": linkage_run,
                "hops": [
                    {"step": "score_band_to_rank", "status": "matched", "evidence_ids": [evidence[0].evidence_id]},
                    {"step": "rank_to_historical_schools", "status": linkage_status,
                     "evidence_ids": [e.evidence_id for e in evidence[1:]]},
                ],
            },
        )

    async def _exec_major_score_lookup(self, ir: GraphQueryIR) -> tuple[list[Evidence], dict, dict]:
        sg = SubgraphAccumulator()
        uid = ir.university_ids[0]
        uname = ir.university_names[0] if ir.university_names else uid
        rows = await self.repo._read(
            """
            MATCH (u:University {entity_id: $uid})-[:OFFERS]->(o:MajorOffering)
            WHERE o.entity_id = $offering_id
               OR EXISTS {
                    MATCH (o)-[:INSTANCE_OF]->(concept:MajorConcept)
                    WHERE $mid IS NOT NULL AND (concept.entity_id = $mid OR concept.name = $major_name)
               }
            MATCH (s:MajorScoreRecord {offering_id: o.entity_id})
            WHERE ($pid IS NULL OR s.province_id = $pid)
              AND ($year IS NULL OR s.year = $year)
              AND ($category IS NULL OR s.category = $category)
              AND ($batch IS NULL OR s.batch = $batch)
              AND ($enrollment_type IS NULL OR s.enrollment_type = $enrollment_type)
              AND ($score_min IS NULL OR s.score >= $score_min)
              AND ($score_max IS NULL OR s.score <= $score_max)
            OPTIONAL MATCH (p:Province {entity_id: s.province_id})
            RETURN o.entity_id AS oid, o.name AS oname, p.name AS province_name, p.entity_id AS pid,
                   s{.record_id,.year,.category,.batch,.enrollment_type,.score,.rank,.low_score_raw,.source_record_id} AS rec
            ORDER BY s.year DESC, s.score DESC
            LIMIT $limit
            """,
            {
                "uid": uid,
                "mid": ir.major_concept_id,
                "major_name": ir.major_name,
                "offering_id": ir.major_offering_id,
                "pid": ir.score_province_id,
                "year": ir.year,
                "category": ir.category,
                "batch": ir.batch,
                "enrollment_type": ir.enrollment_type,
                "score_min": ir.score_min if ir.score_min is not None else ir.score_exact,
                "score_max": ir.score_max if ir.score_max is not None else ir.score_exact,
                "limit": min(6, ir.limit),
            },
        )
        sg.add_node(uid, uname, "University", role="seed")
        evidence: list[Evidence] = []
        for r in rows:
            rec = r["rec"]
            sg.add_node(r["oid"], r["oname"], "MajorOffering", role="matched")
            sg.add_edge(uid, r["oid"], "OFFERS")
            score_node = f"score-node-{rec['record_id']}"
            sg.add_node(
                score_node,
                f"{rec['year']} {rec['category']} {rec['score']}分",
                "MajorScoreRecord",
                role="context",
            )
            sg.add_edge(r["oid"], score_node, "HAS_MAJOR_SCORE")
            if r.get("pid"):
                sg.add_node(r["pid"], r["province_name"], "Province", role="context")
                sg.add_edge(score_node, r["pid"], "FOR_PROVINCE")
            payload = {
                "university_name": uname,
                "major_name": r["oname"],
                "province_name": r.get("province_name"),
                **rec,
            }
            evidence.append(
                Evidence(
                    evidence_id="mscore-" + rec["record_id"],
                    entity_id=r["oid"],
                    entity_type="MajorOffering",
                    title=f"{uname} · {r['oname']}",
                    text=json.dumps(payload, ensure_ascii=False),
                    source_record_id=rec.get("source_record_id") or rec["record_id"],
                    field_path="major_score",
                    data_version=self.data_version,
                    source_kind="structured",
                )
            )
        return evidence, sg.to_dict(), {"operation": ir.operation, "records": len(evidence)}

    async def extract_subgraph_ppr(
        self,
        seed_entities: list[dict],
        query: str,
        max_nodes: int = 50,
        use_ppr: bool = True,
    ) -> tuple[dict, list[dict]]:
        """提取种子实体的有界 2 跳结构子图并运行 PPR，返回可视化子图和 Top 关联节点。"""
        seeds = [e for e in seed_entities if e.get("entity_id")][:4]
        if not seeds:
            return empty_subgraph(), []

        seed_ids = [s["entity_id"] for s in seeds]
        # 关系类型权重：学科与专业边在语义推理中权重更高
        rel_weights = {
            "HAS_DISCIPLINE": 1.2,
            "OFFERS": 1.1,
            "INSTANCE_OF": 1.0,
            "BELONGS_TO": 1.0,
            "LOCATED_IN": 0.9,
        }
        neighbors_query = """
            MATCH (a:Entity) WHERE a.entity_id IN $ids
            CALL (a) {
                MATCH (a)-[r:LOCATED_IN|HAS_DISCIPLINE|OFFERS|INSTANCE_OF|BELONGS_TO]-(b:Entity)
                WHERE NOT b.entity_id IN $exclude
                WITH r, b
                ORDER BY CASE WHEN $question CONTAINS b.name THEN 0 ELSE 1 END,
                         CASE type(r)
                             WHEN 'LOCATED_IN' THEN 0 WHEN 'HAS_DISCIPLINE' THEN 1
                             WHEN 'BELONGS_TO' THEN 2 WHEN 'INSTANCE_OF' THEN 3 ELSE 4 END,
                         b.name, b.entity_id
                LIMIT $per_node
                RETURN collect({
                    b_id: b.entity_id, b_name: b.name, b_type: b.type,
                    src: startNode(r).entity_id, dst: endNode(r).entity_id,
                    rtype: type(r), prov: r.provenance
                }) AS nbrs
            }
            RETURN a.entity_id AS a_id, a.name AS a_name, a.type AS a_type, nbrs
        """
        rows = await self.repo._read(
            neighbors_query,
            {"ids": seed_ids, "exclude": [], "per_node": 12, "question": query},
        )
        direct_ids = {nb["b_id"] for row in rows for nb in row["nbrs"]}
        first_hop = {
            nb["b_id"]: nb
            for row in rows
            for nb in row["nbrs"]
            if nb["b_id"] not in seed_ids and nb["b_type"] not in ("Province", "City")
        }
        # 优先扩展问题点名的专业或学科。地点属于高连接节点，第二跳经地点容易混入同省无关高校。
        frontier = sorted(
            first_hop.values(),
            key=lambda n: (n["b_name"] not in query, -rel_weights.get(n["rtype"], 0.8), n["b_id"]),
        )[:8]
        if frontier:
            rows += await self.repo._read(
                neighbors_query,
                {
                    "ids": [node["b_id"] for node in frontier],
                    "exclude": seed_ids,
                    "per_node": 5,
                    "question": query,
                },
            )

        # 构建局部邻接表与查询词面亲和度
        query_terms = set(re.findall(r"[\u4e00-\u9fff]{2,}", query))
        adjacency: dict[str, list[tuple[str, float]]] = {}
        node_info: dict[str, dict] = {}
        raw_edges: list[tuple[str, str, str, str]] = []

        for r in rows:
            aid = r["a_id"]
            node_info[aid] = {"entity_id": aid, "name": r["a_name"], "type": r["a_type"]}
            adjacency.setdefault(aid, [])
            for nb in r["nbrs"]:
                bid = nb.get("b_id")
                if not bid:
                    continue
                node_info[bid] = {"entity_id": bid, "name": nb["b_name"], "type": nb["b_type"]}
                w = rel_weights.get(nb["rtype"], 0.8)
                # 查询中直接提到的邻接节点名称获得亲和度加权
                if nb["b_name"] and any(t in nb["b_name"] or nb["b_name"] in t for t in query_terms):
                    w *= 2.0
                adjacency.setdefault(aid, []).append((bid, w))
                adjacency.setdefault(bid, []).append((aid, w * 0.7))
                raw_edges.append((nb["src"], nb["dst"], nb["rtype"], nb.get("prov") or "graph"))

        if not node_info:
            return empty_subgraph(), []

        seed_weights = {sid: 1.0 for sid in seed_ids if sid in adjacency}
        ppr_scores = compute_ppr(adjacency, seed_weights, alpha=0.70, iterations=15) if use_ppr else {}

        def neighbor_order(nid: str) -> tuple[float, str]:
            # 消融只替换排序，关系白名单、两跳边界与文本预算保持一致。
            return (-ppr_scores.get(nid, 0.0) if use_ppr else float(nid not in direct_ids), nid)

        ranked_ids = sorted(node_info.keys(), key=lambda nid: (nid not in seed_ids, *neighbor_order(nid)))[
            :max_nodes
        ]
        kept = set(ranked_ids)
        sg = SubgraphAccumulator(max_nodes=max_nodes, max_edges=120)
        for nid in ranked_ids:
            info = node_info[nid]
            role = "seed" if nid in seed_ids else "matched"
            sg.add_node(nid, info["name"], info["type"], role=role, score=ppr_scores.get(nid, 0.0))
        for src, dst, rtype, prov in raw_edges:
            if src in kept and dst in kept:
                sg.add_edge(src, dst, rtype, prov)

        # 在已保留的连通子图内优先考虑问题点名的实体和高 PPR 邻居，省市不进入文本扩展。
        candidate_nodes = sorted(
            (
                nid
                for nid in ranked_ids
                if nid not in seed_ids and node_info[nid]["type"] not in ("Province", "City")
            ),
            key=lambda nid: (node_info[nid]["name"] not in query, *neighbor_order(nid)),
        )
        top_neighbors = [
            {
                **node_info[nid],
                "ppr_score": round(ppr_scores.get(nid, 0.0), 4),
                "hop": 1 if nid in direct_ids else 2,
            }
            for nid in candidate_nodes[:8]
        ]
        return sg.to_dict(ppr_applied=use_ppr), top_neighbors
