"""Dual-layer Agent Memory: Hot Path (Redis session focus + working constraints) & Cold Path (MySQL bi-temporal facts).

Inspired by Mem0 atomic user facts, Zep/Graphiti non-destructive superseding, and AWS Bedrock AgentCore Memory.
"""

import json
import re
from datetime import UTC, datetime
from uuid import UUID

from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from sqlalchemy import select, update

from app.core.errors import DependencyUnavailable
from app.db.cache import RedisJsonStore
from app.models.business import UserMemoryFact
from app.rag.aliases import PROVINCE_FULL_TO_SHORT, extract_honors, normalize_province_names
from app.rag.rewrite import EntityRef

_REMEMBER = """
if redis.call('GET', KEYS[1]) == 'null' then return 0 end
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
return 1
"""

PROVINCE_NAMES = tuple(sorted(set(PROVINCE_FULL_TO_SHORT.values()), key=len, reverse=True))
FACT_LABELS = {
    "home_province": "生源省份",
    "exam_category": "考生类别",
    "score_target": "参考分数",
    "preferred_region": "偏好地区",
    "preferred_honor": "偏好层次",
    "career_interest": "兴趣方向",
    "excluded_preference": "排除条件",
}


class ConversationFocus(BaseModel):
    data_version: str
    entities: list[EntityRef] = Field(max_length=6)
    working_constraints: dict[str, str] = Field(default_factory=dict)


class ConversationMemory:
    """Hot Path：按用户与对话隔离的 Redis 短期工作记忆（带 Lua 墓碑防清除并发写回）。"""

    def __init__(self, redis, namespace: str, ttl: int):
        self.store = RedisJsonStore(redis, namespace, "v1", ttl)

    @staticmethod
    def identifier(user_id, conversation_id: UUID) -> str:
        return f"{user_id}:{conversation_id.hex}"

    async def load(self, user_id, conversation_id: UUID, version: str) -> list[EntityRef]:
        result = await self.store.get_json("focus", self.identifier(user_id, conversation_id))
        if result.value is None:
            return []
        focus = ConversationFocus.model_validate(result.value)
        return focus.entities if focus.data_version == version else []

    async def load_state(self, user_id, conversation_id: UUID, version: str) -> ConversationFocus | None:
        result = await self.store.get_json("focus", self.identifier(user_id, conversation_id))
        if result.value is None:
            return None
        focus = ConversationFocus.model_validate(result.value)
        return focus if focus.data_version == version else None

    async def save(
        self,
        user_id,
        conversation_id: UUID,
        version: str,
        entities: list[dict],
        working_constraints: dict[str, str] | None = None,
    ) -> bool:
        payload = ConversationFocus(
            data_version=version,
            entities=entities[:6],
            working_constraints=working_constraints or {},
        ).model_dump(mode="json")
        key = self.store.key("focus", self.identifier(user_id, conversation_id))
        try:
            return bool(
                await self.store.redis.eval(
                    _REMEMBER, 1, key, json.dumps(payload, ensure_ascii=False), self.store.default_ttl
                )
            )
        except RedisError as exc:
            raise DependencyUnavailable("redis") from exc

    async def clear(self, user_id, conversation_id: UUID) -> None:
        # A tombstone prevents an in-flight request from repopulating the cleared conversation.
        await self.store.set_json("focus", self.identifier(user_id, conversation_id), None)


def extract_user_memory_facts(query: str) -> list[dict[str, str]]:
    """仅从明确的第一人称自我陈述中提取结构化长期偏好，避免把普通客观查询误写入用户画像。"""
    text = normalize_province_names(query.strip())
    if not re.search(
        r"我是|我(?:平时|模考|一模|二模|三模|大概|考了|预计|现在|涨到|降到|目标|偏好|倾向|想去|想在|对|喜欢|不考虑|不想去|排除)"
        r"|(?:模考|一模|二模|三模|估分)(?:大概|大约|考了|涨到|降到|提到|升到|跌到|为|是)?\D{0,4}\d{3}",
        text,
    ):
        return []

    facts: dict[str, str] = {}

    # 1. 生源省份（如“我是江苏物理类考生”“我在浙江高考”）
    for prov in PROVINCE_NAMES:
        if re.search(rf"(?:我是|我在|来自|家在|户籍在|生源地(?:是|在|为)?)\s*{re.escape(prov)}", text):
            facts["home_province"] = prov
            break

    # 2. 考生类别（如“物理类”“历史类”“理科”“文科”“综合”）
    if re.search(r"我是|我选(?:的|了)?|我的(?:类别|科类)|高考|考生|模考", text):
        for cat in ("物理类", "历史类", "理科", "文科", "综合"):
            if cat in text:
                facts["exam_category"] = cat
                break

    # 3. 个人参考分数（如“我是江苏物理类考生，615分”“我大概615分”“模考涨到640分了”“我的目标分数是630分”）
    score_m = re.search(
        r"(?:我(?:平时|现在|目前|大概|大约|估分|模考|一模|二模|三模|考了|预计|涨到|降到|提到|分数|成绩|目标分数)?\D{0,10}"
        r"|(?:模考|一模|二模|三模|估分)(?:大概|大约|考了|涨到|降到|提到|升到|跌到|为|是)?\D{0,4}"
        r"|我是[^，。；！？]{1,14}[，,、\s]*)(\d{3}(?:\.\d+)?)\s*分",
        text,
    )
    if score_m:
        val = float(score_m.group(1))
        if 150 <= val <= 750:
            facts["score_target"] = str(int(val) if val.is_integer() else val)

    # 4. 偏好地区（如“我偏好江浙沪”“我想去北京或上海”“我改看广东高校”）
    pref_reg = re.search(
        r"(?:偏好|倾向|想去|想在|改看|优先考虑|只看)\s*(江浙沪|长三角|珠三角|京津冀|成渝|(?:[\u4e00-\u9fff]{2,4}(?:[、和及或][\u4e00-\u9fff]{2,4}){0,2}))",
        text,
    )
    if pref_reg:
        cand = re.sub(r"(?:的|高校|大学|学校|地区|省份)+$", "", pref_reg.group(1))
        if cand in ("江浙沪", "长三角", "珠三角", "京津冀", "成渝") or any(p in cand for p in PROVINCE_NAMES):
            facts["preferred_region"] = cand

    # 5. 偏好层次（如“我偏好211”“偏好江浙沪211”“优先考虑双一流”）
    if re.search(r"偏好|倾向|想考|优先考虑|目标|只考虑", text):
        honors = [h for h in extract_honors(text) if h in ("985工程", "211工程", "双一流", "公办", "普通本科", "专科（高职）")]
        if honors:
            facts["preferred_honor"] = "、".join(honors[:2])

    # 6. 兴趣方向（如“我对机器人和无人机感兴趣”“对机器人很感兴趣”“我喜欢人工智能方向”）
    interest = re.search(
        r"(?:(?:我)?对|我比较喜欢|我喜欢|感兴趣的方向(?:是|有))\s*([\u4e00-\u9fffA-Za-z0-9、和及与/]{2,36}?)(?:很感兴趣|比较感兴趣|感兴趣|方向|领域|相关|[，。；？！,]|$)",
        text,
    )
    if interest:
        val = interest.group(1).strip("的 ")
        if len(val) >= 2 and val not in ("高校", "大学", "学校", "专业", "什么"):
            facts["career_interest"] = val

    # 7. 排除偏好（如“我不考虑民办”“不想去专科”）
    excl = re.search(r"(?:不考虑|不想去|排除|不要)\s*(民办|专科|高职|中外合作|独立学院|[\u4e00-\u9fff]{2,8}(?:省|市|地区)?)", text)
    if excl:
        facts["excluded_preference"] = excl.group(1)

    return [
        {"fact_key": k, "fact_value": v, "display_label": FACT_LABELS.get(k, k)}
        for k, v in facts.items()
    ]


class LongTermMemory:
    """Cold Path：基于 MySQL 的持久化用户记忆，采用双时态软失效（superseded）治理冲突偏好。"""

    def __init__(self, session_factory):
        self.sessions = session_factory

    @staticmethod
    def _coerce_uid(user_id) -> int | None:
        if isinstance(user_id, bool):
            return None
        if isinstance(user_id, int) and user_id > 0:
            return user_id
        if isinstance(user_id, str) and user_id.isdigit():
            return int(user_id)
        return None

    async def list_facts(self, user_id, *, include_superseded: bool = False) -> list[dict]:
        uid = self._coerce_uid(user_id)
        if uid is None:
            return []
        statuses = ("active", "superseded") if include_superseded else ("active",)
        async with self.sessions() as db:
            rows = (
                await db.execute(
                    select(UserMemoryFact)
                    .where(UserMemoryFact.user_id == uid, UserMemoryFact.status.in_(statuses))
                    .order_by(UserMemoryFact.updated_at.desc(), UserMemoryFact.id.desc())
                    .limit(30)
                )
            ).scalars().all()
        return [
            {
                "id": int(r.id),
                "fact_key": r.fact_key,
                "fact_value": r.fact_value,
                "display_label": r.display_label,
                "status": r.status,
                "source_query": r.source_query,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "superseded_at": r.superseded_at.isoformat() if r.superseded_at else None,
            }
            for r in rows
        ]

    async def upsert_facts(self, user_id, facts: list[dict[str, str]], source_query: str) -> list[dict]:
        """写入新偏好事实；若同一 fact_key 存在不同旧值，非破坏性标记旧值为 superseded。"""
        uid = self._coerce_uid(user_id)
        if uid is None or not facts:
            return []
        saved: list[dict] = []
        now = datetime.now(UTC).replace(tzinfo=None)
        async with self.sessions() as db:
            async with db.begin():
                for item in facts:
                    key, val, label = item["fact_key"], item["fact_value"], item["display_label"]
                    existing = (
                        await db.execute(
                            select(UserMemoryFact).where(
                                UserMemoryFact.user_id == uid,
                                UserMemoryFact.fact_key == key,
                                UserMemoryFact.status == "active",
                            )
                        )
                    ).scalars().all()
                    if existing and all(e.fact_value == val for e in existing):
                        saved.append({"fact_key": key, "fact_value": val, "display_label": label, "action": "kept"})
                        continue
                    new_row = UserMemoryFact(
                        user_id=uid,
                        fact_key=key,
                        fact_value=val,
                        display_label=label,
                        source_query=source_query[:300],
                        status="active",
                    )
                    db.add(new_row)
                    await db.flush()
                    superseded_values = []
                    for old in existing:
                        old.status = "superseded"
                        old.superseded_by_id = new_row.id
                        old.superseded_at = now
                        superseded_values.append(old.fact_value)
                    saved.append(
                        {
                            "id": int(new_row.id),
                            "fact_key": key,
                            "fact_value": val,
                            "display_label": label,
                            "action": "superseded" if superseded_values else "created",
                            "previous": superseded_values,
                        }
                    )
        return saved

    async def delete_fact(self, user_id, fact_id: int) -> bool:
        uid = self._coerce_uid(user_id)
        if uid is None:
            return False
        async with self.sessions() as db:
            async with db.begin():
                res = await db.execute(
                    update(UserMemoryFact)
                    .where(
                        UserMemoryFact.id == fact_id,
                        UserMemoryFact.user_id == uid,
                        UserMemoryFact.status != "deleted",
                    )
                    .values(status="deleted")
                )
                return (res.rowcount or 0) > 0

    async def clear_all(self, user_id) -> int:
        uid = self._coerce_uid(user_id)
        if uid is None:
            return 0
        async with self.sessions() as db:
            async with db.begin():
                res = await db.execute(
                    update(UserMemoryFact)
                    .where(UserMemoryFact.user_id == uid, UserMemoryFact.status != "deleted")
                    .values(status="deleted")
                )
                return int(res.rowcount or 0)
