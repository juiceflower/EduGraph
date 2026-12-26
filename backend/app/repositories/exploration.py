"""迁移后的地图、历史录取与一分一段查询，全部使用固定参数化模板。"""

import json

from fastapi import HTTPException

from app.data.fractional import bands
from app.repositories.graph import GraphRepository


class ExplorationRepository(GraphRepository):
    async def provinces(self):
        # 从高校已核验的地区标识聚合，地图上的数值不依赖地名模糊匹配。
        return await self._read(
            "MATCH (u:University) WITH u.province_id AS id,count(u) AS count "
            "OPTIONAL MATCH (p:Province {entity_id:id}) "
            "RETURN id AS entity_id,p.name AS name,count ORDER BY count DESC",
            {},
        )

    async def cities(self, province):
        return await self._read(
            "MATCH (u:University {province_id:$id}) "
            "RETURN u.city_id AS entity_id,u.city_name AS name,count(u) AS count "
            "ORDER BY count DESC,name LIMIT 500",
            {"id": province},
        )

    async def schools(self, major=False):
        query = (
            "MATCH (u:University) WHERE EXISTS { MATCH (s:MajorScoreRecord {university_id:u.entity_id}) } "
            if major
            else "MATCH (u:University) WHERE EXISTS { MATCH (s:ScoreRecord {university_id:u.entity_id}) } "
        )
        return await self._read(
            query + "RETURN u.entity_id AS entity_id,u.name AS name ORDER BY name LIMIT 4000", {}
        )

    async def offerings(self, uid):
        return await self._read(
            "MATCH (o:MajorOffering {university_id:$id}) "
            "WHERE EXISTS { MATCH (s:MajorScoreRecord {offering_id:o.entity_id}) } "
            "RETURN o.entity_id AS entity_id,o.name AS name,o.degree AS degree "
            "ORDER BY name,entity_id LIMIT 5000",
            {"id": uid},
        )

    async def conditions(self, uid, offering=""):
        # 每所高校单独获取实际组合，避免全库66万条排序后截断导致部分高校永远不可选。
        head = (
            "MATCH (s:MajorScoreRecord {university_id:$uid,offering_id:$offering}) "
            if offering
            else "MATCH (s:ScoreRecord {university_id:$uid}) "
        )
        return await self._read(
            head + "WITH DISTINCT s.province_id AS pid,s.year AS year,s.category AS category,"
            "s.batch AS batch,s.enrollment_type AS enrollment_type "
            "MATCH (p:Province {entity_id:pid}) RETURN pid AS province_id,p.name AS province_name,"
            "year,category,batch,enrollment_type ORDER BY province_name,year DESC,category,batch LIMIT 10000",
            {"uid": uid, "offering": offering},
        )

    async def major_scores(
        self, offering, province, category, batch, year, cursor, limit, enrollment_type=""
    ):
        rows = await self._read(
            "MATCH (s:MajorScoreRecord {offering_id:$offering,province_id:$province,category:$category,batch:$batch}) "
            "WHERE ($year IS NULL OR s.year=$year) "
            "AND ($enrollment_type='' OR s.enrollment_type=$enrollment_type) AND s.record_id>$cursor "
            "RETURN s{.record_id,.year,.category,.batch,.enrollment_type,.score,.rank,.low_score_raw,"
            ".parse_status,.source_record_id,.data_version} AS item ORDER BY s.record_id LIMIT $take",
            dict(
                offering=offering,
                province=province,
                category=category,
                batch=batch,
                year=year,
                enrollment_type=enrollment_type,
                cursor=cursor,
                take=limit + 1,
            ),
        )
        items = [r["item"] for r in rows[:limit]]
        return {"items": items, "next_cursor": items[-1]["record_id"] if len(rows) > limit else None}

    async def fractional_coverage(self):
        return await self._read(
            "MATCH (t:FractionalTable)-[:FOR_PROVINCE]->(p:Province) "
            "RETURN t.table_id AS table_id,p.entity_id AS province_id,p.name AS province_name,"
            "t.year AS year,t.category AS category,t.degree AS degree,t.row_count AS row_count "
            "ORDER BY province_name,year DESC,category,degree LIMIT 1000",
            {},
        )

    async def fractional(self, table_id, score, offset, limit):
        rows = await self._read(
            "MATCH (t:FractionalTable {table_id:$id}) RETURN properties(t) AS item LIMIT 1", {"id": table_id}
        )
        if not rows:
            raise HTTPException(404, "该一分一段表不存在")
        table = rows[0]["item"]
        # 只解析选中的一张表，通常数百行，不在请求中展开全部22万条分段。
        items = bands(json.loads(table.pop("detail_json")))
        if score is not None:
            items = [
                r for r in items if r["score_low"] is not None and r["score_low"] <= score <= r["score_high"]
            ]
        return {
            "table": table,
            "items": items[offset : offset + limit],
            "total_count": len(items),
            "next_offset": offset + limit if offset + limit < len(items) else None,
        }
