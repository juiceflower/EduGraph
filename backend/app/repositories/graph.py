import time

from neo4j import READ_ACCESS, AsyncDriver, Query


class GraphRepository:
    """固定、有界、参数化的只读查询；不接受客户端或模型生成的任意 Cypher。"""

    def __init__(self, driver: AsyncDriver, database: str, timeout: float = 5, metrics=None):
        self.driver, self.database, self.timeout = driver, database, timeout
        self.metrics = metrics

    async def _read(self, cypher: str, parameters: dict) -> list[dict]:
        # 统计实际 Cypher 调用，而不是只统计 HTTP 次数：专业详情一次回源包含多个查询。
        started = time.perf_counter()
        if self.metrics:
            self.metrics.inc("neo4j.queries")
        try:
            async with self.driver.session(
                database=self.database, default_access_mode=READ_ACCESS
            ) as session:
                result = await session.run(Query(cypher, timeout=self.timeout), parameters)
                return [record.data() async for record in result]
        finally:
            if self.metrics:
                self.metrics.observe("neo4j.ms", (time.perf_counter() - started) * 1000)

    async def university_by_name(self, name: str) -> list[dict]:
        return await self._read(
            "MATCH (u:University {name:$name}) RETURN u{.entity_id,.legacy_id,.name,.province_id,.city_id,.description,.data_version} AS university LIMIT 5",
            {"name": name},
        )

    async def offerings(self, university_id: str, limit: int = 20) -> list[dict]:
        return await self._read(
            "MATCH (m:MajorOffering {university_id:$id}) RETURN m{.entity_id,.name,.degree,.duration,.university_id} AS offering ORDER BY m.entity_id LIMIT $limit",
            {"id": university_id, "limit": min(max(limit, 1), 50)},
        )

    async def scores(
        self, university_id: str, province_id: str, year: int, category: str, batch: str, limit: int = 20
    ) -> list[dict]:
        return await self._read(
            "MATCH (s:ScoreRecord {university_id:$uid,province_id:$pid,year:$year,category:$category,batch:$batch}) "
            "RETURN s{.record_id,.year,.category,.batch,.enrollment_type,.score,.rank,.low_score_raw,.parse_status,.source_record_id,.data_version} AS score "
            "ORDER BY s.record_id LIMIT $limit",
            {
                "uid": university_id,
                "pid": province_id,
                "year": year,
                "category": category,
                "batch": batch,
                "limit": min(max(limit, 1), 50),
            },
        )
