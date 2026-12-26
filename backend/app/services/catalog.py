"""目录业务规则与公共缓存编排；HTTP 参数校验和数据访问继续留在各自层。"""

from fastapi import HTTPException


class CatalogService:
    def __init__(self, repository, cache=None):
        self.repo, self.cache = repository, cache

    async def _cached(self, scope, parameters, loader, ttl=None, negative=False):
        # 离线工具可以只传 Repository，在线应用始终注入进程级缓存服务。
        if self.cache is None:
            return await loader()
        return await self.cache.get(scope, {**parameters,"catalog_schema":"browse-v2"}, loader, ttl, negative)

    async def _direct(self, loader):
        return await loader() if self.cache is None else await self.cache.direct(loader)

    async def entity(self, identifier, kinds):
        item = await self.repo.entity(identifier)
        if item["type"] not in kinds:
            raise HTTPException(404, "实体类型不匹配")
        return item

    async def university(self, identifier):
        return await self._cached(
            "detail-university",
            {"entity_id": identifier},
            lambda: self.entity(identifier, ("University",)),
            negative=True,
        )

    async def university_majors(self, identifier):
        async def load():
            # 重建内部直接访问 Repository，避免嵌套占用同一回源闸门导致等待自身。
            await self.entity(identifier, ("University",))
            return {
                "items": await self.repo.related(identifier),
                "coverage": "仅已导入的专业及学科；缺失不代表学校未开设",
            }

        return await self._cached("university-majors", {"entity_id": identifier}, load, negative=True)

    async def major(self, identifier):
        async def load():
            item = await self.entity(identifier, ("MajorConcept", "MajorOffering"))
            item["related"] = await self.repo.related(identifier)
            item["universities"] = await self.repo.universities_for_major(identifier)
            return item

        return await self._cached("detail-major", {"entity_id": identifier}, load, negative=True)

    async def major_universities(self, identifier):
        async def load():
            await self.entity(identifier, ("MajorConcept", "MajorOffering"))
            return {"items": await self.repo.universities_for_major(identifier)}

        return await self._cached("major-universities", {"entity_id": identifier}, load, negative=True)

    async def page(self, *args, **kwargs):
        # 搜索条件和翻页长尾组合多，当前没有访问分布证据；首版不把所有列表页塞进 Redis。
        return await self._direct(lambda: self.repo.page(*args, **kwargs))

    async def options(self):
        ttl = self.cache.settings.cache_options_ttl if self.cache else None
        return await self._cached("options", {}, self.repo.options, ttl)

    async def resolve(self, q):
        async def load():
            return {"items": await self.repo.resolve(q)}

        return await self._direct(load)

    async def neighbors(self, identifier, depth, relation):
        ttl = self.cache.settings.cache_graph_ttl if self.cache else None
        return await self._cached(
            "graph",
            {"entity_id": identifier, "depth": depth, "relation": relation},
            lambda: self.repo.neighbors(identifier, depth, relation),
            ttl,
            negative=True,
        )

    async def coverage(self, identifier):
        async def load():
            return {
                "items": await self.repo.coverage(identifier),
                "notice": "历史录取资料；全局条件仅为有界预览，请选择高校获取实际覆盖；不预测录取概率",
            }

        ttl = self.cache.settings.cache_options_ttl if self.cache else None
        return await self._cached("score-coverage", {"university_id": identifier,"revision":"admissions-20261214"}, load, ttl)

    async def score_page(self, uid, pid, year, category, batch, enrollment="", cursor="", limit=50):
        # Key 显式覆盖所有返回值相关字段；year=None 与空招生类型也保留，不能遗漏分页条件。
        params = {
            "revision": "admissions-20261214",
            "university_id": uid,
            "province_id": pid,
            "year": year,
            "category": category,
            "batch": batch,
            "enrollment_type": enrollment,
            "cursor": cursor,
            "limit": limit,
        }
        ttl = self.cache.settings.cache_scores_ttl if self.cache else None
        return await self._cached(
            "scores",
            params,
            lambda: self.repo.score_page(uid, pid, year, category, batch, enrollment, cursor, limit),
            ttl,
        )
