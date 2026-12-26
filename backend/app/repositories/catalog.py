import base64
import json

from fastapi import HTTPException

from app.data.normalize import normalized_name
from app.repositories.graph import GraphRepository


def unpack(cursor):
    if not cursor:
        return "", ""
    try:
        value = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        if not isinstance(value, list) or len(value) != 2 or not all(isinstance(x, str) for x in value):
            raise ValueError()
        return value
    except Exception as exc:
        raise HTTPException(422, "无效游标") from exc


class CatalogRepository(GraphRepository):
    async def resolve(self, q):
        rows = await self._read(
            "MATCH (n:Entity) WHERE n.name CONTAINS $q RETURN n{.entity_id,.name,.type} AS item ORDER BY item.name,item.entity_id LIMIT 20",
            {"q": q},
        )
        return [r["item"] for r in rows]

    async def page(
        self,
        kind,
        q="",
        province="",
        city="",
        honor="",
        degree="",
        duration="",
        discipline="",
        cursor="",
        limit=20,
        university_id="",
        major_id="",
    ):
        after, aid = unpack(cursor)
        # 简称仅做完整输入映射，不能把“西北大学”中的“北大”误改写。
        q = normalized_name(q).replace(" ", "").casefold()
        q = {"北大": "北京大学", "清华": "清华大学"}.get(q, q) if kind == "University" else q
        duration = {"4年": "四年", "3年": "三年", "5年": "五年"}.get(duration, duration)
        # Label selection is a closed authored template, never user interpolation.
        head = {
            "University": "MATCH (n:University)",
            "MajorConcept": "MATCH (n:MajorConcept)",
            "MajorOffering": "MATCH (n:MajorOffering)",
        }[kind]
        predicate = """ WHERE ($q='' OR toLower(replace(n.normalized_name,' ','')) CONTAINS $q)
        AND ($province='' OR n.province_id=$province) AND ($city='' OR n.city_id=$city)
        AND ($honor='' OR $honor IN n.honor_tags) AND ($degree='' OR n.degree=$degree)
        AND ($duration='' OR n.duration=$duration OR EXISTS {MATCH (o:MajorOffering)-[:INSTANCE_OF]->(n) WHERE o.duration=$duration})
        AND ($discipline='' OR EXISTS {MATCH (n)-[:BELONGS_TO]->(d:Discipline {entity_id:$discipline})}
          OR EXISTS {MATCH (o:MajorOffering)-[:INSTANCE_OF]->(n) MATCH (o)-[:BELONGS_TO]->(d:Discipline {entity_id:$discipline})}
          OR EXISTS {MATCH (n)-[:BELONGS_TO]->(:SubDiscipline)-[:BELONGS_TO]->(d:MainDiscipline {entity_id:$discipline})}
          OR EXISTS {MATCH (o:MajorOffering)-[:INSTANCE_OF]->(n) MATCH (o)-[:BELONGS_TO]->(:SubDiscipline)-[:BELONGS_TO]->(d:MainDiscipline {entity_id:$discipline})})
        AND ($university_id='' OR n.university_id=$university_id OR EXISTS {MATCH (o:MajorOffering {university_id:$university_id})-[:INSTANCE_OF]->(n)})
        AND ($major_id='' OR EXISTS {MATCH (n)-[:OFFERS]->(m:MajorOffering {entity_id:$major_id})} OR EXISTS {MATCH (n)-[:OFFERS]->(:MajorOffering)-[:INSTANCE_OF]->(m:MajorConcept {entity_id:$major_id})})
        """
        parameters = dict(
            q=q,
            province=province,
            city=city,
            honor=honor,
            degree=degree,
            duration=duration,
            discipline=discipline,
            university_id=university_id,
            major_id=major_id,
            after=after,
            aid=aid,
            take=limit + 1,
        )
        total = (await self._read(head + predicate + " RETURN count(n) AS n", parameters))[0]["n"]
        rows = await self._read(
            head
            + predicate
            + """ AND (n.normalized_name>$after OR (n.normalized_name=$after AND n.entity_id>$aid))
        RETURN n{.entity_id,.name,.normalized_name,.type,.province_name,.city_name,.honor_tags,.degree,.duration,.data_version} AS item
        ORDER BY n.normalized_name,n.entity_id LIMIT $take""",
            parameters,
        )
        items = [r["item"] for r in rows[:limit]]
        next_cursor = (
            base64.urlsafe_b64encode(
                json.dumps([items[-1]["normalized_name"], items[-1]["entity_id"]]).encode()
            ).decode()
            if len(rows) > limit
            else None
        )
        return {
            "items": items,
            "next_cursor": next_cursor,
            "total_count": total,
            "coverage": "高校完整目录；专业为已导入子集，临时概念非标准专业目录",
        }

    async def entity(self, identifier):
        rows = await self._read(
            "MATCH (n:Entity {entity_id:$id}) RETURN properties(n) AS item LIMIT 1", {"id": identifier}
        )
        if not rows:
            raise HTTPException(404, "实体不存在")
        item = rows[0]["item"]
        raw = json.loads(item.pop("raw_json", "{}"))
        item["historical_notice"] = "历史图谱资料，更新时间未知，不代表最新官方信息"
        if item["type"] == "University":
            item["address"] = raw.get("detailLocation")
            try:
                item["rank_info"] = json.loads(raw.get("rankInfo", "{}"))
            except ValueError:
                item["rank_info"] = {}
        return item

    async def related(self, identifier):
        return [
            r["item"]
            for r in await self._read(
                """MATCH (n:Entity {entity_id:$id})-[r:OFFERS|INSTANCE_OF|HAS_DISCIPLINE|BELONGS_TO]-(m:Entity)
            RETURN DISTINCT m{.entity_id,.name,.type,.degree,.duration} AS item ORDER BY item.name,item.entity_id LIMIT 50""",
                {"id": identifier},
            )
        ]

    async def universities_for_major(self, identifier):
        return [
            r["item"]
            for r in await self._read(
                """MATCH (m:Entity {entity_id:$id})
        CALL { WITH m MATCH (u:University)-[:OFFERS]->(m) RETURN u
          UNION WITH m MATCH (o:MajorOffering)-[:INSTANCE_OF]->(m) MATCH (u:University)-[:OFFERS]->(o) RETURN u }
        RETURN DISTINCT u{.entity_id,.name,.type,.province_name} AS item ORDER BY item.name,item.entity_id LIMIT 50""",
                {"id": identifier},
            )
        ]

    async def options(self):
        rows = await self._read(
            """MATCH (n:Entity) WHERE n:Province OR n:City OR n:Discipline
        OPTIONAL MATCH (n)-[:BELONGS_TO]->(p:Province)
        RETURN n{.entity_id,.name,.type,province_id:p.entity_id} AS item ORDER BY item.name LIMIT 700""",
            {},
        )
        tags = await self._read(
            "MATCH (u:University) UNWIND u.honor_tags AS tag RETURN DISTINCT tag ORDER BY tag LIMIT 100", {}
        )
        return {"regions": [r["item"] for r in rows], "honors": [r["tag"] for r in tags]}

    async def neighbors(self, identifier, depth, relation):
        await self.entity(identifier)
        node_map = {}
        edge_map = {}
        frontier = [identifier]
        visited = set()
        for _ in range(depth):
            next_ids = []
            for center in frontier[:20]:
                if center in visited:
                    continue
                visited.add(center)
                rows = await self._read(
                    """MATCH (a:Entity {entity_id:$id})
                OPTIONAL MATCH (a)-[r:LOCATED_IN|BELONGS_TO|HAS_DISCIPLINE|OFFERS|INSTANCE_OF]-(b:Entity)
                WHERE $relation='' OR type(r)=$relation
                RETURN a{.entity_id,.name,.type} AS a,b{.entity_id,.name,.type} AS b,type(r) AS type,
                startNode(r).entity_id AS source,endNode(r).entity_id AS target,r.provenance AS provenance
                ORDER BY type,b.entity_id LIMIT 20""",
                    {"id": center, "relation": relation},
                )
                for row in rows:
                    node_map[row["a"]["entity_id"]] = row["a"]
                    if row["b"] and len(node_map) < 100 and len(edge_map) < 150:
                        b = row["b"]
                        node_map[b["entity_id"]] = b
                        next_ids.append(b["entity_id"])
                        key = (row["source"], row["type"], row["target"])
                        edge_map[key] = {k: row[k] for k in ("source", "target", "type", "provenance")}
            frontier = next_ids
        return {
            "nodes": list(node_map.values()),
            "edges": list(edge_map.values()),
            "limited": True,
            "max_depth": depth,
        }

    async def coverage(self, uid=""):
        # 全局只作为有界兼容预览；新界面通过 /admissions/schools 获取完整高校列表。
        head = "MATCH (s:ScoreRecord {university_id:$uid}) " if uid else "MATCH (s:ScoreRecord) WITH s LIMIT 3000 "
        rows = await self._read(
            head + """MATCH (u:University {entity_id:s.university_id}),(p:Province {entity_id:s.province_id})
        RETURN DISTINCT u.entity_id AS university_id,u.name AS university_name,
        p.entity_id AS province_id,p.name AS province_name,s.year AS year,s.category AS category,s.batch AS batch,s.enrollment_type AS enrollment_type
        ORDER BY university_name,province_name,year,category,batch,enrollment_type LIMIT 10000""",
            {"uid": uid},
        )
        return rows

    async def score_page(self, uid, pid, year, category, batch, enrollment="", cursor="", limit=50):
        rows = await self._read(
            """MATCH (s:ScoreRecord {university_id:$uid,province_id:$pid,category:$category,batch:$batch})
        WHERE ($year IS NULL OR s.year=$year) AND ($enrollment='' OR s.enrollment_type=$enrollment) AND s.record_id>$after
        RETURN s{.*} AS item ORDER BY s.record_id LIMIT $take""",
            dict(
                uid=uid,
                pid=pid,
                year=year,
                category=category,
                batch=batch,
                enrollment=enrollment,
                after=cursor,
                take=limit + 1,
            ),
        )
        items = [r["item"] for r in rows[:limit]]
        for i in items:
            i.pop("raw_json", None)
            i.setdefault("score", None)
            i.setdefault("rank", None)
        return {"items": items, "next_cursor": items[-1]["record_id"] if len(rows) > limit else None}
