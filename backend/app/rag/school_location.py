"""高校所在地与历史校名取证。校史保留原片段，地点读取现校的目录记录。"""

import hashlib
import json
import re
import unicodedata

from app.rag.contracts import Evidence
from app.rag.graph_ir import SubgraphAccumulator
from app.rag.presentation import evidence_text

LOCATION = re.compile(
    r"所在(?:的)?(?:城市|省市|省份|地区|区县|地级市|地市|行政区)|所在地|校址|地址|"
    r"(?:哪(?:一?[个座])?|什么)(?:城市|省(?:份|市)?|地级市|市区|区县|地方)|"
    r"(?:位于|在|落在|地处)(?:哪里|哪儿|何处|哪(?=[啊呀呢吗，。？！；?\s]|$))|坐落"
)
NON_LOCATION = re.compile(
    r"专业(?:分数|排名|培养)|招生|录取|投档|一分一段|分数|位次|开设|统计|办学(?:特色|定位)"
)
HISTORICAL_PLACE = re.compile(
    r"原址|旧址|建校(?:地点|时)|创办(?:地点|时)|初创|(?:最初|早期|当年|最早).{0,20}(?:办学|校址|城|在)"
)
NAME_LOOKUP = re.compile(
    r"对应哪(?:一)?所|对应的?(?:高校|大学|学校|全称)|全称(?:是|叫|为)|简称(?:是|对应)|是哪(?:一)?所"
)
HISTORY_INTENT = re.compile(
    r"校史|沿革|曾用名|旧校名|旧称|旧名|原名|原称|前身|现在叫|现校名|如今叫|今天叫|后来(?:改成|改称|更名)"
)
SCHOOL_END = r"(?:大学堂|大学|学院|学堂|学校|书院|分校|分院)"
CURRENT_REQUEST = re.compile(r"现校名|现名|今天|如今|现在|对应|哪(?:一)?所|后来|演变|改成|后来称|传承学校")
QUOTED = re.compile(r"""[“「『"‘]([^”」』"’\n]{2,35})[”」』"’]""")
ANCHOR = re.compile(rf"[\u4e00-\u9fffA-Za-z0-9]{{2,28}}{SCHOOL_END}")

# 这些简称允许地区消歧。其他已维护简称继续使用现有项目词典。
AMBIGUOUS_ALIASES = {
    "交大": ("上海交通大学", "西安交通大学", "北京交通大学", "西南交通大学"),
    "东大": ("东南大学", "东北大学"),
    "南大": ("南京大学", "南昌大学"),
    "海大": ("中国海洋大学", "海南大学"),
    "湖大": ("湖南大学", "湖北大学"),
}
BRANCH_SUFFIX = re.compile(
    r"^(?:分校|分院|校区|师范馆|农业科|农科|速成科|工学院|农学院|教育学院|医学院|[\u4e00-\u9fff]{1,4}(?:系|分校|分院|科))"
)
DIRECT_NAME = re.compile(r"(?:初名|原名|原称|时名|取名|曾名|定名为|更名为|改称|改名为|早期名称为)[\s“「“]*$")
FORMATION = re.compile(r"合并|合校|组建|合并成立")
ORIGIN = re.compile(r"前身|渊源|溯源|可(?:以)?追溯|肇始|源起|发端|创建于|创办于|始建于|创立于")


def plain_location(question: str) -> bool:
    """目录所在地问句保留数值和图谱等专用意图。"""
    return bool(LOCATION.search(question) and not NON_LOCATION.search(question) and not HISTORICAL_PLACE.search(question))


def historical_subject(question: str) -> str | None:
    """优先读用户点名的历史全称，兼容不带引号的倒查。"""
    question = unicodedata.normalize("NFKC", question)
    if not HISTORY_INTENT.search(question) or not CURRENT_REQUEST.search(question):
        return None
    for subject in QUOTED.findall(question):
        if ANCHOR.fullmatch(subject):
            return subject
    name = rf"[\u4e00-\u9fffA-Za-z0-9]{{2,28}}?{SCHOOL_END}"
    patterns = (
        rf"(?:曾用名|旧校名|旧称|旧名|原名|原称|前身)(?:叫作|名为|是|为|叫)?[\s:：]*({name})(?=[，。？,?；;\s]|$)",
        rf"^(?:请问|想知道|想查|想核对|帮我查一下|查一下|请查)?\s*({name})(?=现在|如今|今天|后来|对应|是(?:哪|什么))",
    )
    for pattern in patterns:
        if match := re.search(pattern, question):
            subject = re.sub(r"的(?:学校|高校|院校|大学)$", "", match[1])
            if subject == match[1] or LOCATION.search(question):
                return subject
    return None


def ambiguous_alias(question: str) -> str | None:
    if not (plain_location(question) or NAME_LOOKUP.search(question)):
        return None
    for alias in AMBIGUOUS_ALIASES:
        if alias in QUOTED.findall(question):
            return alias
        if re.search(
            rf"(?:^|[\s，。？！：]|请问|想问|想查|帮我查|我想知道|[\u4e00-\u9fff]{{2,6}}的)"
            rf"\s*{alias}(?=\s|位于|怎么|在|是|具体|坐落|的|[，？?。]|$)",
            question,
        ):
            return alias
    return None


def _history_matches(text: str, alias: str, owner: str):
    """按每次出现附近的叙述判定关系，分院、院系和只被提及的名称不能当本校旧称。"""
    for match in re.finditer(re.escape(alias), text):
        pos, end = match.span()
        left = text[max(0, pos - 90) : pos].replace("\n", " ")
        right = text[end : end + 120].replace("\n", " ")
        if BRANCH_SUFFIX.match(right) or re.match(r"[（(][^）)]{0,20}(?:分院|分校)[）)]", right):
            continue
        # 在别校校史中出现“旧名（现某校）”时允许使用这条旁证，保留文档实际归属。
        if other := re.match(r"[（(]现(?:为|名为|称)?\s*([^()（）]{3,32})[）)]", right):
            yield other[1], "校史旁证标出现校名", 4, pos
            continue
        line = re.split(r"[。！？；]", left)[-1]
        following = re.split(r"[。！？]", right)[0]
        if re.search(r"对口援建|援建|参与支持|弘扬|的校名来历|的优良传统", line + following):
            continue
        if re.search(r"并非|不是|从未|不属于|未曾|传言|误认为", line + following):
            continue
        # 多校合并可以解释现校的组成关系，展示时保留“合并”字样。
        merger = FORMATION.search(right)
        names_owner = owner in right or re.search(r"由原|源于原", line)
        if merger and merger.start() < 72 and names_owner:
            yield owner, "参与合并或组建", 4, pos
        elif DIRECT_NAME.search(line) or re.search(r"先后(?:被)?命名(?:为)?[^。；]{0,60}$", line):
            yield owner, "曾用校名或更名沿革", 4, pos
        elif ORIGIN.search(line[-65:]) and not re.search(r"校名来历|命名来历", line):
            yield owner, "校史记录中的前身或源流", 3, pos
        elif transition := re.search(
            rf"(?:更名为|改为|改称|改名为|复更名为)(?:{re.escape(owner)}|现名)", right[:80]
        ):
            # “某校的专业并入，后来改现名”不代表原学校整体改名。
            if not re.search(
                r"专业并入|学院并入|[院系]并入|分院|分校|部分|师资", right[: transition.start()]
            ):
                yield owner, "曾用校名或更名沿革", 4, pos


async def historical_candidates(repo, alias: str, version: str, focus: list[str], index_search=None) -> list[dict]:
    """用全文索引找精确文字，再验证关系。排序以关系强度优先，全文分数只用于次序。"""
    async def fetch_index():
        return await repo._read(
            """
        CALL db.index.fulltext.queryNodes('evidence31_fulltext',$q,{limit:200}) YIELD node,score
        WHERE node.entity_type='University' AND node.field_path='intro' AND node.data_version=$version
          AND node.text CONTAINS $alias AND node.source_record_id IS NOT NULL
        RETURN node.entity_id AS owner,node.title AS name,node.chunk_id AS id,node.text AS text,
               node.source_record_id AS source,properties(node)['source_url'] AS url,score
        ORDER BY score DESC,id LIMIT 60
            """,
            {"q": f'text:"{alias}"', "alias": alias, "version": version},
        )

    rows = (await index_search(fetch_index) if index_search else await fetch_index()) or []
    matches = {}

    def include(candidates):
        for row in candidates:
            for target, relation, rank, start in _history_matches(row["text"], alias, row["name"]):
                if focus and target not in focus:
                    continue
                weight = (rank, target == row["name"], row["score"])
                if target not in matches or weight > matches[target]["weight"]:
                    matches[target] = {
                        "name": target,
                        "relation": relation,
                        "weight": weight,
                        "evidence": row,
                        "excerpt_offset": start,
                    }

    include(rows)
    if not matches:
        # 小范围只读补查高校简介，覆盖全文分析器漏召的精确文本。
        fallback = await repo._read(
            """
            MATCH (u:University) WHERE u.description CONTAINS $alias AND u.source_record_id IS NOT NULL
            WITH u,size(split(u.description,$alias)[0]) AS pos
            RETURN u.entity_id AS owner,u.name AS name,u.source_record_id AS source,
                   substring(u.description,CASE WHEN pos < 150 THEN 0 ELSE pos-150 END,400) AS text
            ORDER BY name LIMIT 30
            """,
            {"alias": alias},
        )
        for row in fallback:
            key = hashlib.sha256(f"{version}|{row['source']}|{alias}|{row['text']}".encode()).hexdigest()
            row.update(id=f"history-{key}", url=None, score=0)
        include(fallback)
    if not matches:
        return []
    roster = await repo._read(
        """
        MATCH (u:University) WHERE u.name IN $names
        RETURN u{.entity_id,.name,.type} AS school
        ORDER BY u.name LIMIT 60
        """,
        {"names": list(matches)},
    )
    confirmed = [{**matches[row["school"]["name"]], "school": row["school"]} for row in roster]
    if not confirmed:
        return []
    strongest = max(item["weight"][0] for item in confirmed)
    return sorted(
        (item for item in confirmed if item["weight"][0] == strongest),
        key=lambda item: (-item["weight"][1], -item["weight"][2], item["name"]),
    )


async def retrieve_school_location(repo, schools, filters, version):
    """结构化地点与校史原文各保留一条，避免证据排序挤掉历史依据。"""
    school_ids = [school["entity_id"] for school in schools]
    rows = await repo._read(
        """
        MATCH (u:University) WHERE u.entity_id IN $ids
        OPTIONAL MATCH (u)-[r:LOCATED_IN]->(c)
        RETURN u{.entity_id,.name,.type,.province_name,.city_name,.source_record_id,address:properties(u)['address']} AS school,
               c{.entity_id,.name,.type} AS place, properties(r)['provenance'] AS provenance
        ORDER BY school.entity_id, place.entity_id LIMIT 20
        """,
        {"ids": school_ids},
    )
    evidence = []
    graph = SubgraphAccumulator()
    by_school = {}
    for row in rows:
        school = row["school"]
        uid = school["entity_id"]
        by_school.setdefault(uid, school)
        graph.add_node(uid, school["name"], "University", role="seed")
        if place := row["place"]:
            graph.add_node(place["entity_id"], place["name"], place["type"], role="matched")
            graph.add_edge(uid, place["entity_id"], "LOCATED_IN", row["provenance"] or "graph")
    history = filters.get("history_matches", [])
    history_by_id = {item["school"]["entity_id"]: item for item in history}
    sections = []
    for school in schools:
        uid = school["entity_id"]
        school_row = by_school.get(uid)
        location = None
        if school_row and school_row["source_record_id"]:
            values = {
                key: school_row[key]
                for key in ("name", "type", "province_name", "city_name", "address")
                if school_row.get(key)
            }
            if any(values.get(key) for key in ("province_name", "city_name", "address")):
                location = Evidence(
                    evidence_id=f"fact-{uid}",
                    entity_id=uid,
                    entity_type="University",
                    title=school["name"],
                    text=json.dumps(values, ensure_ascii=False),
                    source_record_id=school_row["source_record_id"],
                    data_version=version,
                    source_kind="structured",
                    field_path="properties",
                )
        item = history_by_id.get(uid)
        section = {"name": school["name"], "location": location.evidence_id if location else None}
        if item:
            row = item["evidence"]
            historical = Evidence(
                evidence_id=row["id"],
                entity_id=row["owner"],
                entity_type="University",
                title=row["name"],
                text=row["text"],
                source_record_id=row["source"],
                data_version=version,
                source_url=row.get("url"),
                field_path="intro",
            )
            evidence.append(historical)
            section.update(
                history=historical.evidence_id, relation=item["relation"], offset=item["excerpt_offset"]
            )
        if location:
            evidence.append(location)
        sections.append(section)
    # 同一旁证可指向多个学校；保留一次原文，展示层仍可分别引用。
    return (
        list({item.evidence_id: item for item in evidence}.values()),
        graph.to_dict(),
        {
            "history_name": filters.get("history_name"),
            "history_count": filters.get("history_count", 0),
            "alias": filters.get("location_alias"),
            "sections": sections,
        },
    )


def _history_excerpt(text: str, offset: int, alias: str, school: str) -> str:
    # Keep the complete sentence around the old name, plus the next sentence if it names the successor.
    boundaries = list(re.finditer(r"[。！？!?]", text))
    start = max((item.end() for item in boundaries if item.end() <= offset), default=0)
    following = [item.end() for item in boundaries if item.end() > offset + len(alias)]
    end = following[0] if following else len(text)
    next_end = following[1] if len(following) > 1 else len(text)
    if school in text[end:next_end] and next_end - start <= 320:
        end = next_end
    wanted_start, wanted_end = start, end
    if end - start > 320:
        start = max(start, offset - 110)
        end = min(end, start + 320)
    excerpt = ("…" if start > wanted_start else "") + text[start:end] + ("…" if end < wanted_end else "")
    return re.sub(r"\s+", " ", excerpt).strip().replace("[", "【").replace("]", "】").replace("*", "＊")


def format_historical_location(evidence: list[dict], meta: dict) -> str:
    refs = {item["evidence_id"]: item for item in evidence}
    alias = meta.get("history_name") or meta.get("alias")
    alias = alias.replace("[", "【").replace("]", "】")
    if meta.get("history_name"):
        lines = [f"「{alias}」的现校关联需结合校史沿革来看。"]
        if meta["history_count"] > 1:
            lines.append(
                f"库内有 {meta['history_count']} 所高校的校史明确涉及该源流，可按现校名或所在地进一步确认。"
            )
    else:
        lines = [f"当前高校目录的简称映射中，「{alias}」对应以下学校。"]
    for item in meta["sections"]:
        name = item["name"].replace("[", "【").replace("]", "】").replace("*", "＊")
        lines.append(f"\n**{name}**")
        if historical := refs.get(item.get("history")):
            excerpt = _history_excerpt(historical["text"], item["offset"], alias, item["name"])
            lines.append(f"{item['relation']}：{excerpt} [{historical['evidence_id']}]")
        if location := refs.get(item["location"]):
            lines.append(f"现校所在地：{evidence_text(location)} [{location['evidence_id']}]")
        else:
            lines.append("当前目录缺少可核对的地点记录。")
    if meta["history_count"] > len(meta["sections"]):
        lines.append(f"这里列出 {len(meta['sections'])} 所，可补充地区或现校名继续查询。")
    lines.append("\n以上为历史资料。")
    return "\n".join(lines)
