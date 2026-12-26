from fastapi import HTTPException

from app.repositories.personal import PersonalRepository


class PersonalService:
    def __init__(self, resources, graph):
        self.repo = PersonalRepository(resources.sessions)
        self.graph = graph
        self.version = resources.settings.data_version

    async def remove(self, user_id, identifier):
        await self.repo.remove(user_id, identifier)

    async def add_history(self, user_id, body):
        await self.repo.add_history(user_id, body, self.version)

    async def clear(self, user_id):
        await self.repo.clear(user_id)

    async def listing(self, kind, user_id, before, limit):
        rows = await self.repo.list(kind, user_id, before, limit)
        items = [
            {
                "id": str(r.id),
                "entity_id": r.entity_id,
                "type": r.entity_type,
                "name": r.display_name_snapshot,
            }
            if kind == "favorites"
            else {
                "id": str(r.id),
                "query_text": r.query_text,
                "route": r.route,
                "filters": r.filters_json,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows[:limit]
        ]
        return {"items": items, "next_cursor": str(rows[limit - 1].id) if len(rows) > limit else None}

    async def save(self, user_id, identifier):
        e = await self.graph.entity(identifier)
        if e["type"] not in ("University", "MajorConcept", "MajorOffering"):
            raise HTTPException(422, "只能收藏高校和专业")
        await self.repo.favorite(user_id, e, self.version)
