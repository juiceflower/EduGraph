"""高校复合问答的两条取证路径。专业原文必须经实际开设关系归属于目标高校。"""

import asyncio
import hashlib
import re
import unicodedata

from app.data.normalize import valid_description
from app.rag.contracts import Evidence
from app.rag.graph_ir import SubgraphAccumulator

PROFILE = re.compile(
    r"(?:学校|高校|院校)?办学(?:特色|侧重|特点|概况|定位|理念|方向|特征|优势|有什么特点|情况)"
    r"|学校(?:简介|特色|特点|概况|整体情况|有什么特点|介绍)"
    r"|院校(?:定位|概况|简介)|高校(?:概况|简介)|校情|学校办学"
)
PEDAGOGY = re.compile(
    r"培养(?:内容|方案|计划|方向|目标|重点|方式|要求|特色|原文|说明)"
    r"|(?:主要|平时|会|都)?学(?:些?什么|哪些(?:核心)?课程)"
    r"|(?:主要|都)?有哪些(?:核心)?课程|课程(?:设置|安排|内容|体系|有哪些|都学什么)?|主修|实训|学哪些|怎么学"
    r"|怎么培养|如何培养|教些什么|怎么教"
)
EXAMPLE = re.compile(
    r"举(?:一例|个例子|一个)|任选|任意|选(?:一门|一个)|挑(?:一门|一个)"
    r"|某(?:一|个|一个)(?:具体)?(?:开设)?专业|一个(?:该校|本校|这所学校|它)?(?:实际)?(?:开设)?专业"
)
CLAUSE = re.compile(r"[，,。;；？！?!：:\n]")
LEAD_IN = re.compile(
    r"^(?:(?:以及|还有|顺便|然后|接着|接下来|同时|另外|另一方面|并且|和|与|及|再|并|也|先|分别|请|想|"
    r"介绍|说明|说完|讲完|说说|讲讲|聊聊|看看|看下|谈谈|梳理|概括|给出|列出|补充|了解|查询|"
    r"这所学校|这个学校|该校|本校|它|的|开设的|开设|关于)\s*)+"
)
PROFILE_TERMS = (
    "办学特色",
    "办学定位",
    "办学理念",
    "办学优势",
    "人才培养",
    "育人",
    "学科优势",
    "办学",
    "学校",
)
TRAINING_TERMS = ("培养", "课程", "掌握", "实践教学", "学习", "实训", "专业能力", "技能")
COURSE_TERMS = ("课程", "主要学习", "主要学", "主干课", "专业课", "必修", "选修", "教学内容")
PRACTICE_TERMS = ("实践", "实训", "实习", "实验")


def program_request(query: str, school: dict, entities: list[dict]) -> dict | None:
    """识别同一问题中的校情与专业培养，保留明确点名的完整专业名。"""
    text = unicodedata.normalize("NFKC", query).replace(unicodedata.normalize("NFKC", school["name"]), "")
    if not PROFILE.search(text) or not PEDAGOGY.search(text):
        return None
    known_names = {
        unicodedata.normalize("NFKC", e["name"])
        for e in entities
        if e["type"] in ("MajorConcept", "MajorOffering")
    }
    if "专业" not in text and not any(name in text for name in known_names):
        return None
    terms = (
        COURSE_TERMS
        if re.search(r"课程|主修|学什么|学哪些", text)
        else PRACTICE_TERMS
        if "实训" in text
        else TRAINING_TERMS
    )
    if EXAMPLE.search(text) and not any(name in text for name in known_names):
        # 泛问可选择一个有真实说明的开设实例。点名查询必须走后面的精确名称校验。
        return {"school": school["name"], "selection": "example", "name": None, "terms": list(terms)}

    names = set()
    for clause in CLAUSE.split(PROFILE.sub("，", text)):
        cue = PEDAGOGY.search(clause)
        if not cue:
            continue
        quoted = re.findall(r"[“「](.+?)[”」]", clause[: cue.start()])
        if quoted:
            names.update(quoted)
            continue
        phrase = clause[: cue.start()].strip().removesuffix("的").strip().removesuffix("专业").strip()
        phrase = LEAD_IN.sub("", phrase).strip()
        phrase = re.sub(r"(?:这个|该|的)$", "", phrase).strip()
        if 2 <= len(phrase) <= 50 and re.fullmatch(r"[\w()（）·+&/、 -]+", phrase):
            if phrase not in ("专业", "该专业", "这个专业", "所开设专业", "专业的", "具体专业"):
                names.add(phrase)
    # 前置课程问法如“它的课程呢（软件工程）”，只有明确的完整专业实体才用于回填。
    if not names:
        named = {name for name in known_names if name in text}
        names = {name for name in named if not any(name != other and name in other for other in named)}
    name = next(iter(names)) if len(names) == 1 else None
    selection = "named" if name and "、" not in name else "unresolved"
    return {
        "school": school["name"],
        "selection": selection,
        "name": name if selection == "named" else None,
        "terms": list(terms),
        "dated_timetable": bool(re.search(r"20\d{2}.*(?:逐学期|每学期|课程表|课表)", text)),
    }


def _source(item: dict, field: str, entity_type: str, version: str) -> Evidence | None:
    """从当前派生图取原文，并用来源记录保留其实际导入批次。"""
    text = item.get("description") or ""
    source = item.get("source_record_id")
    source_version = item.get("data_version")
    if not source_version or not source or not source.startswith(f"{source_version}:") or not valid_description(text):
        return None
    # 证据版本描述当前查询使用的图谱快照。目录资产可以来自后来纳入该快照的批次。
    key = hashlib.sha256(f"{version}\n{item['entity_id']}\n{source}\n{field}\n{text}".encode()).hexdigest()
    return Evidence(
        evidence_id=f"catalog-{key}",
        entity_id=item["entity_id"],
        entity_type=entity_type,
        field_path=field,
        text=text,
        title=item["name"],
        source_record_id=source,
        data_version=version,
    )


def _indexed(row: dict, field: str, entity: dict, entity_type: str, version: str) -> Evidence | None:
    chunk = row.get("chunk")
    if chunk and chunk.get("source_record_id") and valid_description(chunk.get("text") or ""):
        return Evidence(
            evidence_id=chunk["chunk_id"],
            entity_id=entity["entity_id"],
            entity_type=entity_type,
            field_path=field,
            text=chunk["text"],
            title=entity["name"],
            source_record_id=chunk["source_record_id"],
            data_version=version,
            source_url=chunk.get("source_url"),
        )
    return _source(entity, field, entity_type, version)


async def retrieve_school_program(
    repo, school: dict, request: dict, version: str, run_channel=None
) -> tuple[list[Evidence], dict, dict]:
    """按学校简介与校内历史培养说明分别取证，每类至多返回一条。"""

    async def profile():
        return await repo._read(
            """
            MATCH (u:University {entity_id:$uid})
            OPTIONAL MATCH (c:Evidence31 {entity_id:u.entity_id, field_path:'intro', data_version:$version})
            WHERE size(trim(coalesce(c.text,''))) >= 40 AND c.source_record_id IS NOT NULL
            RETURN u{.entity_id,.name,.description,.source_record_id,.data_version} AS entity,
                   c{.chunk_id,.text,.source_record_id,source_url:properties(c)['source_url']} AS chunk
            ORDER BY size([word IN $terms WHERE c.text CONTAINS word]) DESC, c.chunk_id
            LIMIT 1
        """,
            {"uid": school["entity_id"], "version": version, "terms": list(PROFILE_TERMS)},
        )

    async def program():
        if request["selection"] == "unresolved" or request.get("dated_timetable"):
            return []
        normalized_name = request["name"].replace(" ", "") if request["name"] else None
        return await repo._read(
            """
            MATCH (:University {entity_id:$uid})-[r:OFFERS]->(o:MajorOffering)
            WHERE $name IS NULL OR replace(replace(replace(o.name,'（','('),'）',')'),' ','') = $name
            WITH o,r ORDER BY o.name,o.entity_id LIMIT 400
            CALL (o) {
                OPTIONAL MATCH (c:Evidence31 {entity_id:o.entity_id, field_path:'description', data_version:$version})
                WHERE size(trim(coalesce(c.text,''))) >= 40 AND c.source_record_id IS NOT NULL
                  AND any(word IN $terms WHERE c.text CONTAINS word)
                RETURN c ORDER BY size([word IN $terms WHERE c.text CONTAINS word]) DESC, c.chunk_id LIMIT 1
            }
            RETURN o{.entity_id,.name,.description,.source_record_id,.data_version} AS entity,
                   properties(r)['provenance'] AS provenance,
                   c{.chunk_id,.text,.source_record_id,source_url:properties(c)['source_url']} AS chunk
            ORDER BY CASE WHEN c IS NOT NULL THEN 0
                          WHEN any(word IN $terms WHERE o.description CONTAINS word) THEN 1 ELSE 2 END,
                     o.name,o.entity_id LIMIT 12
        """,
            {
                "uid": school["entity_id"],
                "version": version,
                "name": normalized_name,
                "terms": request["terms"],
            },
        )

    if run_channel is None:
        school_rows, offerings = await asyncio.gather(profile(), program())
    else:
        school_rows, offerings = await asyncio.gather(
            run_channel("school_intro", profile), run_channel("school_offering", program),
        )
    overview = (
        _indexed(school_rows[0], "intro", school_rows[0]["entity"], "University", version)
        if school_rows
        else None
    )
    selected = None
    graph = SubgraphAccumulator()
    graph.add_node(school["entity_id"], school["name"], "University", role="seed")
    for row in offerings or []:
        entity = row["entity"]
        evidence = _indexed(row, "description", entity, "MajorOffering", version)
        if evidence and any(word in evidence.text for word in request["terms"]):
            selected = evidence
            graph.add_node(entity["entity_id"], entity["name"], "MajorOffering", role="matched")
            graph.add_edge(school["entity_id"], entity["entity_id"], "OFFERS", row["provenance"] or "graph")
            break
    # 没有培养资料时，仍可在子图核对点名专业的真实开设边，正文不拿边充当培养证据。
    if not selected and request["selection"] == "named" and offerings:
        row = offerings[0]
        entity = row["entity"]
        graph.add_node(entity["entity_id"], entity["name"], "MajorOffering")
        graph.add_edge(school["entity_id"], entity["entity_id"], "OFFERS", row["provenance"] or "graph")
    if offerings is None:
        status = "unavailable"
    elif selected:
        status = "matched"
    elif request.get("dated_timetable"):
        status = "unsupported_detail"
    elif request["selection"] == "unresolved":
        status = "ambiguous_name"
    else:
        status = "no_description" if offerings else "no_offering"
    meta = {
        **request,
        "overview": overview.evidence_id if overview else None,
        "overview_unavailable": school_rows is None,
        "program": selected.evidence_id if selected else None,
        "program_name": selected.title if selected else request["name"],
        "program_status": status,
    }
    return [e for e in (overview, selected) if e], graph.to_dict(), meta


def _excerpt(text: str, terms: tuple[str, ...] | list[str], limit: int = 230) -> str:
    """从原文挑相关句，正文可简短展示，抽屉仍可查看原证据。"""
    sentences = [re.sub(r"\s+", " ", line).strip() for line in re.split(r"(?<=[。；！？])", text) if line.strip()]
    ranked = sorted(range(len(sentences)), key=lambda i: (-sum(t in sentences[i] for t in terms), i))
    used, length = [], 0
    for i in ranked:
        if not used or (length + len(sentences[i]) <= limit and any(t in sentences[i] for t in terms)):
            used.append(i)
            length += len(sentences[i])
        if length >= limit or len(used) >= 2:
            break
    excerpt = "".join(sentences[i] for i in sorted(used))
    if len(excerpt) > limit:
        # 长句从命中位置附近截取，以免切掉培养目标，只剩文档前言。
        offset = min((excerpt.index(t) for t in terms if t in excerpt), default=0)
        start = max(0, offset - 22) if offset >= limit // 2 else 0
        excerpt = (
            ("…" if start else "")
            + excerpt[start : start + limit]
            + ("…" if len(excerpt) > start + limit else "")
        )
    return excerpt.replace("[", "【").replace("]", "】").replace("*", "＊")


def format_school_program(evidence: list[dict], meta: dict) -> str:
    items = {e["evidence_id"]: e for e in evidence}
    intro = items.get(meta["overview"])
    program = items.get(meta["program"])
    school = meta["school"].replace("[", "【").replace("]", "】").replace("*", "＊")
    lines = [f"**学校特色 · {school}**"]
    if intro:
        lines.append(f"{_excerpt(intro['text'], PROFILE_TERMS)} [{intro['evidence_id']}]")
    else:
        lines.append("学校简介查询暂时不可用。" if meta.get("overview_unavailable") else "现有资料缺少可核对的学校简介。")
    shared = meta.get("program_shared_schools", 0)
    if shared:
        lines.append(f"\n**已核对本校开设，培养原文为通用专业资料**（{shared} 所高校的目录使用相同文本）")
    else:
        lines.append("\n**本校专业培养内容**（目录资料）")
    if program:
        name = program["title"].replace("[", "【").replace("]", "】").replace("*", "＊")
        lines.append(f"{name}：{_excerpt(program['text'], meta['terms'])} [{program['evidence_id']}]")
    else:
        lines.append(
            {
                "ambiguous_name": "请补充要查的专业全称，或说明只需举一个本校专业的例子。",
                "no_offering": "当前图谱没有匹配到本校的相应专业开设记录。",
                "no_description": "已找到该校开设记录，但缺少能回答该问题的培养原文。",
                "unsupported_detail": "现有历史专业说明无法核对指定年份的逐学期课程表。请以该校当年发布的培养方案为准。",
                "unavailable": "本校专业开设与培养资料查询暂时不可用。",
            }[meta["program_status"]]
        )
    lines.append("\n以上为历史资料摘录。")
    return "\n".join(lines)
