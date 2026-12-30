"""Translate a learning goal into scoped searches and assemble citation-backed catalogue matches."""

import asyncio
import hashlib
import re
from collections import defaultdict

from app.rag.aliases import extract_honors, normalize_province_names
from app.rag.catalog_index import CatalogIndex, CatalogScope, index_tokens
from app.rag.contracts import Evidence, Route, SourceRecord
from app.rag.graph_ir import SubgraphAccumulator
from app.rag.retrieval import record_channel, weighted_rrf
from app.rag.source_spans import display_text

_REQUEST = re.compile(r"想(?:同时|系统)?(?:学|做|找|从事|研究|了解)|希望(?:学|做|从事)|感兴趣|喜欢|按(?:课程|内容|培养|就业)|根据.{0,12}(?:内容|技能)|(?:哪些|什么)专业.{0,8}(?:会教|能学|涉及|相关)")
_ACADEMIC = re.compile(r"专业|高校|大学|院校|学校|学科")
_CURRENT_OR_NUMERIC = re.compile(r"录取|投档|分数|位次|分段表|今年|最新|现任|未来薪资|[12]\d{3}\s*年")
_GAP = re.compile(
    r"专业方向|课程设置|培养资料|就业前景|志愿填报|比较推荐|有哪些|有什么|有没有|哪所|哪些|哪个|哪种|"
    r"最匹配|相关的|这方面|这类|我想学|我想做|我想从事|我喜欢|我对|感兴趣|希望学习|希望学|"
    r"想学|想做|想从事|想找|想研究|喜欢|推荐|请帮我|帮我|适合我|适合|对应的|能学到|会教|能学|"
    r"开设的|开设|提供的|知识库|历史资料|查找|只考虑|只看|仅看|限定|范围内|一个|几个|"
    r"本科|专科|高职|高校|大学|院校|学校|专业|课程|方向|有哪些|想知道|学习|都涉及|同时|并且|各自|分别|请问"
)
_GENERIC_TOKENS = frozenset("什么 哪些 想要 相关 内容 学生 培养 方面 方向 专业 工作 技能 实践 掌握 基础 主要 未来 研究 以及 我想 设计 应用 技术".split())
_SCOPE_ID = re.compile(r"\n实体标识：([a-fA-F0-9-]{36})$")
_LITERAL_SCHOOL = re.compile(r"[“「\"]([^”」\"]{3,30}(?:大学|学院|专科学校))[”」\"]")
_SCOPED_SCHOOL = re.compile(r"(?:只看|仅看|限于|只考虑|在|查)\s*([\u3400-\u9fff]{2,23}?(?:大学|学院|职业学校|专科学校))(?=的|[，。；?\s]|$)")
_NO_TOPIC = re.compile(r"(?:方向|课程|目标).{0,6}(?:没想好|没有想好|还不知道)|(?:没有|还没有|暂无)(?:学习)?(?:目标|方向)")
_GOAL_PREFIX = re.compile(
    r"(?:(?:我(?:以后|将来|未来)?|以后|将来|未来)?(?:想|希望|喜欢)|对)"
    r"(?:同时|系统)?(?:学习|学|研究|做|了解|从事)?"
)
_CAREER_EVIDENCE = re.compile(r"就业|从业|岗位|可从事|毕业后|工作方向|就业去向")
_ALTERNATE_TERMS = {
    "建筑信息模型": ("BIM",), "卫星影像": ("遥感图像",), "声音拾取": ("拾音", "录音"),
    "电子商务": ("电商",), "电商": ("电子商务",), "飞控": ("飞行控制",),
    "电力系统分析": ("电力系统",), "风险评估": ("风险分析",),
    "制版": ("制板", "打板", "结构设计"), "面料": ("服装材料", "纺织材料", "纺织品"),
}


def discovery_request(query: str) -> bool:
    return bool(_ACADEMIC.search(query) and _REQUEST.search(query) and not _CURRENT_OR_NUMERIC.search(query))


def _queries(query: str, filtered: str) -> tuple[list[str], bool]:
    prefix = _GOAL_PREFIX.search(filtered)
    if prefix:
        focus = re.split(r"[，。；？！,;!?]|(?:有哪些|有什么|有哪所|哪些专业)", filtered[prefix.end():], maxsplit=1)[0]
        filtered = focus.strip() or filtered
    text = _GAP.sub(" ", filtered)
    text = re.sub(r"(?:就业|岗位|职业)(?:机会|领域|方向)?|方面的工作|方面|我的目标|所学|所教|也想|只要|都能|最好", " ", text)
    conjunctive = bool(re.search(r"同时|并且|都要|都涉及|既.{2,30}又", query))
    separators = r"[，。；？！、,;!?：:\n]+|以及|还想|并且"
    if conjunctive:
        # A conjunction must satisfy every stated aspect on the same source binding.
        text = re.sub(r"[既又]", "，", text)
        separators += "|和|及|与"
    parts = [" ".join(part.split()).strip("的在有是吗呢 ") for part in re.split(separators, text)]
    parts = [part for part in dict.fromkeys(parts) if len(part) >= 3 and set(index_tokens(part)) - _GENERIC_TOKENS]
    if conjunctive:
        return parts, True
    return [" ".join(parts)[:160]] if parts else [], False


async def plan_discovery(query: str, index: CatalogIndex) -> Route:
    revision = await asyncio.to_thread(index.revision)
    if revision is None:
        return Route(kind="insufficient_evidence", reason="当前无法查询培养与岗位资料。可使用高校、专业目录核对开设记录。")
    explicit = _SCOPE_ID.search(query)
    prompt = query[:explicit.start()] if explicit else query
    schools, provinces = await asyncio.to_thread(index.resolve, prompt, explicit[1].lower() if explicit else "")
    by_name = {row["title"]: row for row in schools}
    school_rows = [
        row for row in schools if not any(row["title"] != name and row["title"] in name for name in by_name)
    ]
    if explicit:
        school_rows = [row for row in schools if row["id"] == explicit[1].lower()]
    possible_names = _LITERAL_SCHOOL.findall(prompt) + _SCOPED_SCHOOL.findall(prompt)
    named_scope_missing = any(name not in by_name and not any(title in name for title in by_name) for name in possible_names)
    if (explicit and not school_rows) or named_scope_missing:
        return Route(kind="clarify", reason="请确认当前目录中要限定的高校全称。")
    if len(school_rows) > 4 or re.search(r"排除|不在|只要非|不要(?:[\u4e00-\u9fff]{2,10})(?:大学|学院|省|市)", prompt):
        return Route(kind="clarify", reason="请给出可正向筛选的高校或单一省份，并说明要查的课程、技能或岗位。")
    filtered = normalize_province_names(prompt)
    for row in school_rows:
        filtered = filtered.replace(normalize_province_names(row["title"]), " ")
    named_provinces = [name for name in provinces if name in filtered]
    if len(named_provinces) > 1 or ("本科" in filtered and re.search(r"专科|高职", filtered)):
        return Route(kind="clarify", reason="请选一个省份和一个培养层次，再按内容查专业。")
    province = named_provinces[0] if named_provinces else ""
    degree = "专科" if re.search(r"专科|高职", filtered) else "本科" if "本科" in filtered else ""
    honors = tuple(extract_honors(filtered))
    if province:
        filtered = re.sub(re.escape(province) + r"(?:省|市|自治区)?", " ", filtered)
    filtered = re.sub(r"985(?:工程)?|211(?:工程)?|双一流|民办|公办", " ", filtered)
    topics, strict = _queries(prompt, filtered)
    if _NO_TOPIC.search(prompt) or not topics or (strict and not 2 <= len(topics) <= 3):
        return Route(kind="clarify", reason="请给出一至三个具体课程、技能或岗位关键词。")
    fields = "career_info" if re.search(r"从事|岗位|就业|职业方向|将来做", prompt) and not re.search(r"课程|想学|学习", prompt) else ""
    scope = CatalogScope(tuple(row["id"] for row in school_rows), province, degree, honors)
    return Route(
        kind="program_discovery", entities=[{"entity_id": r["id"], "type": "University", "name": r["title"]} for r in school_rows],
        filters={"discovery": {"revision": revision, "topics": topics, "strict": strict, "field": fields,
                              "scope": {"schools": scope.schools, "province": scope.province, "degree": scope.degree, "honors": scope.honors}}},
        reason="把学习目标或岗位方向拆成内容检索条件，并核对命中专业的开设关系",
    )


def _expanded_topic(topic: str) -> str:
    variants = [variant for key, alternatives in _ALTERNATE_TERMS.items() if key in topic for variant in alternatives]
    return " ".join([topic, *variants])


def _topic_match(topic: str, text: str) -> bool:
    terms = {t for t in index_tokens(_expanded_topic(topic)) if len(t) > 1} - _GENERIC_TOKENS
    actual = terms & set(index_tokens(text))
    if not terms:
        return False
    exact_ascii = any(t.isascii() and t.isalpha() and len(t) >= 3 for t in actual)
    return exact_ascii or len(actual) >= max(2, min(4, (len(terms) + 3) // 4))


async def discover(service, request: dict, trace: dict, evidence_budget: int):
    index = service.catalog_index
    vectors = getattr(service, "catalog_vectors", None)
    use_dense = bool(
        vectors is not None
        and service.s.rag_catalog_vector_enabled
        and vectors.available_for(request["revision"])
    )
    scope = CatalogScope(**request["scope"])
    topics = request["topics"]

    async def retrieve_topic_lexical(topic):
        expanded = _expanded_topic(topic)
        return await asyncio.to_thread(index.search, expanded, scope, 48, request["field"])

    async def retrieve_topic_dense(topic):
        vec = await service._query_vector(topic, "catalog-discovery")
        return await asyncio.to_thread(vectors.search, vec, scope, index, 48, request["field"], 0.28)

    async with asyncio.TaskGroup() as group:
        lex_tasks = [
            group.create_task(
                service._run_channel(trace, "catalog_passages", lambda t=topic: retrieve_topic_lexical(t))
            )
            for topic in topics
        ]
        dense_tasks = [
            group.create_task(
                service._run_channel(
                    trace,
                    "catalog_vector",
                    lambda t=topic: retrieve_topic_dense(t),
                    timeout=service.s.rag_vector_timeout,
                )
            )
            for topic in topics
        ] if use_dense else []

    hits: dict[int, dict] = {}
    ranks: dict[str, list[str]] = {}
    rank_weights: dict[str, float] = {}
    document_topics: dict[str, dict[str, list[int]]] = defaultdict(dict)
    raw_documents: list[list[str]] = []

    for idx, (topic, lex_task) in enumerate(zip(topics, lex_tasks, strict=True)):
        raw_lex = lex_task.result() or []
        lex_rows = [r for r in raw_lex if _topic_match(topic, r["text"])]
        if request["field"] == "career_info" and len({r["document_id"] for r in lex_rows}) < 4:
            alternatives = await service._run_channel(
                trace,
                "catalog_career_in_description",
                lambda t=topic: asyncio.to_thread(index.search, _expanded_topic(t), scope, 48, "description"),
            )
            lex_rows.extend(
                r for r in (alternatives or []) if _CAREER_EVIDENCE.search(r["text"]) and _topic_match(topic, r["text"])
            )

        dense_rows = []
        if dense_tasks:
            raw_dense = dense_tasks[idx].result() or []
            # 稠密语义通道基于 BGE-base-zh-v1.5 在 36,867 条上下文片段上的实测分布校准：
            # 词面已命中的放宽到 0.28；零词面重合的新概念“举一反三”要求 >= 0.33（无关噪音 < 0.315）。
            dense_rows = [
                r for r in raw_dense
                if float(r.get("dense_score", 0.0)) >= 0.33 or _topic_match(topic, r["text"])
            ]
            if dense_rows:
                trace["channels"].append("catalog_vector")

        combined_docs = list(dict.fromkeys([r["document_id"] for r in raw_lex] + [r["document_id"] for r in dense_rows]))[:30]
        raw_documents.append(combined_docs)

        lex_key = f"{topic}:lex"
        ranks[lex_key] = [str(r["id"]) for r in lex_rows]
        rank_weights[lex_key] = 0.55 if dense_tasks else 1.0
        if dense_tasks:
            vec_key = f"{topic}:vec"
            ranks[vec_key] = [str(r["id"]) for r in dense_rows]
            rank_weights[vec_key] = 0.45

        for row in lex_rows + dense_rows:
            hits[row["id"]] = row
            seen = document_topics[row["document_id"]].setdefault(topic, [])
            if row["id"] not in seen:
                seen.append(row["id"])

    all_failed = all(t.result() is None for t in lex_tasks) and (not dense_tasks or all(t.result() is None for t in dense_tasks))
    if all_failed or (any(t.result() is None for t in lex_tasks) and not use_dense and (request["strict"] or not hits)):
        trace["degraded_reasons"].append("required_path_unavailable")
        return [], [], SubgraphAccumulator().to_dict()

    if request["strict"]:
        # Join aspect evidence at the parent document even when the second passage fell outside its top-k.
        parents = list(dict.fromkeys(document for docs in raw_documents for document in docs))
        expanded = await service._run_channel(trace, "catalog_parent_passages", lambda: asyncio.to_thread(index.siblings, parents))
        if expanded is None and not any(len(found) == len(topics) for found in document_topics.values()):
            trace["degraded_reasons"].append("required_path_unavailable")
            return [], [], SubgraphAccumulator().to_dict()
        for row in expanded or []:
            for topic in topics:
                if _topic_match(topic, row["text"]):
                    hits[row["id"]] = row
                    seen = document_topics[row["document_id"]].setdefault(topic, [])
                    if row["id"] not in seen:
                        seen.append(row["id"])
                        ranks[f"{topic}:lex"].append(str(row["id"]))
        trace["catalog_parents_examined"] = len(parents)

    ranked, active_weights, _ = weighted_rrf(ranks, rank_weights, k=20)
    if active_weights:
        trace.setdefault("catalog_fusion_weights", active_weights)
    candidate_ids = [int(key) for key in ranked if len(document_topics[hits[int(key)]["document_id"]]) == len(topics)][:24]
    trace.setdefault("stages", {})["catalog_candidates"] = [str(key) for key in candidate_ids]
    ranker, _ = service.catalog_ranking_policy()
    trace["catalog_ranking_policy"] = ranker
    if ranker == "qwen" and not service.catalog_ranker.ready:
        service.warm_catalog_in_background()
        if len(candidate_ids) > 1:
            trace["catalog_waiting_for_ranker"] = True
        ranker = "lexical"
    if ranker != "lexical" and len(candidate_ids) > 1:
        ids = candidate_ids[:12]
        contexts = [hits[key]["heading_context"] + "\n" + hits[key]["text"] for key in ids]
        rerank = service.catalog_ranker.rank if ranker == "qwen" else service.models.rank
        result, report = await service.retrieval_channels.run(
            f"catalog_rank_{ranker}", lambda: rerank("；".join(topics), contexts), max(8, service.s.rag_rerank_timeout)
        )
        record_channel(trace, f"catalog_rank_{ranker}", report)
        if result is not None and sorted(row["index"] for row in result) == list(range(len(ids))):
            ordered = [ids[row["index"]] for row in sorted(result, key=lambda row: -row["score"])]
            candidate_ids = ordered + candidate_ids[len(ids):]
            trace["channels"].append(f"catalog_rank_{ranker}")

    documents = list(dict.fromkeys(hits[key]["document_id"] for key in candidate_ids))
    bindings = await service._run_channel(trace, "catalog_bindings", lambda: asyncio.to_thread(index.bindings, documents, scope))
    if bindings is None or await asyncio.to_thread(index.revision) != request["revision"]:
        trace["degraded_reasons"].append("required_path_unavailable")
        return [], [], SubgraphAccumulator().to_dict()

    graph = SubgraphAccumulator()
    evidence = []
    matches = []
    used_offerings = set()
    used_names = set()
    for key in candidate_ids:
        hit = hits[key]
        options = bindings.get(hit["document_id"], [])
        option = next((row for row in options if row["offering_id"] not in used_offerings and row["title"] not in used_names), None)
        if option is None:
            continue
        positions = document_topics[hit["document_id"]]
        covered_here = {topic for topic, ids in positions.items() if key in ids}
        needed = [positions[topic][0] for topic in topics if topic not in covered_here]
        selected_passages = list(dict.fromkeys([key, *needed]))
        if len(evidence) + len(selected_passages) > evidence_budget:
            continue
        used_offerings.add(option["offering_id"])
        used_names.add(option["title"])
        graph.add_node(option["school_id"], option["school"], "University", role="seed")
        graph.add_node(option["offering_id"], option["title"], "MajorOffering", role="matched")
        graph.add_edge(option["school_id"], option["offering_id"], "OFFERS", option["edge_provenance"])
        evidence_ids = []
        source_scope = "shared" if hit["shared_schools"] > 1 else "school_attributed" if option["school_attributed"] else "catalog_entry"
        for selected in selected_passages:
            row = hits[selected]
            digest = hashlib.sha256(f"{request['revision']}|{row['document_id']}|{row['start']}|{option['offering_id']}".encode()).hexdigest()
            evidence_ids.append(f"catalog-v8-{digest}")
            evidence.append(Evidence(
                evidence_id=evidence_ids[-1], entity_id=option["offering_id"], entity_type="MajorOffering",
                title=f"{option['school']} · {option['title']}", text=row["text"], source_record_id=option["source_record"],
                field_path=row["field"], data_version=service.s.data_version, source_kind="catalog_passage",
                source_scope=source_scope, document_id=row["document_id"], source_start=row["start"], source_end=row["end"],
                source_records=[
                    SourceRecord(role="offering", record_id=option["offering_id"], source_record_id=option["source_record"]),
                    SourceRecord(role="school", record_id=option["school_id"], source_record_id=option["school_source"]),
                ],
            ))
        matches.append({**option, "evidence_ids": evidence_ids, "scope": source_scope, "shared_schools": hit["shared_schools"]})
        if len(matches) == 3:
            break
    return evidence, matches, graph.to_dict()


def format_discovery(evidence: list[dict], matches: list[dict]) -> str:
    if not matches:
        return "目录中没有找到同时符合这些条件的可引用材料。可以补充专业方向、课程名称或更换检索条件。"
    sources = {e["evidence_id"]: e for e in evidence}
    sections = ["根据历史目录的培养或就业材料，找到以下有开设记录的专业。"]
    for item in matches:
        title, school = display_text(item["title"]), display_text(item["school"])
        scope_note = {
            "shared": f"通用专业资料（{item['shared_schools']} 所学校的目录使用相同文本）",
            "catalog_entry": "目录中的专业资料",
            "school_attributed": "含明确院校指代的资料",
        }[item["scope"]]
        passages = "\n".join(
            f"「{display_text(re.sub(r'\s+', ' ', sources[key]['text']).strip())}」 [{key}]" for key in item["evidence_ids"]
        )
        sections.append(f"**{title} · {school}**\n{scope_note}\n{passages}")
    return "\n\n".join(sections)
