from sqlalchemy import delete, select
from sqlalchemy.dialects.mysql import insert

from app.models import Favorite, SearchHistory


class PersonalRepository:
    def __init__(self, sessions):
        self.sessions = sessions

    async def list(self, kind, user_id, before, limit):
        model = Favorite if kind == "favorites" else SearchHistory
        async with self.sessions() as db:
            stmt = select(model).where(model.user_id == user_id)
            if before:
                stmt = stmt.where(model.id < before)
            return (await db.scalars(stmt.order_by(model.id.desc()).limit(limit + 1))).all()

    async def favorite(self, user_id, e, version):
        async with self.sessions.begin() as db:
            stmt = insert(Favorite).values(
                user_id=user_id,
                entity_id=e["entity_id"],
                entity_type=e["type"],
                display_name_snapshot=e["name"],
                data_version=version,
            )
            await db.execute(stmt.on_duplicate_key_update(display_name_snapshot=e["name"]))

    async def remove(self, user_id, identifier):
        async with self.sessions.begin() as db:
            await db.execute(
                delete(Favorite).where(Favorite.user_id == user_id, Favorite.entity_id == identifier)
            )

    async def add_history(self, user_id, body, version):
        async with self.sessions.begin() as db:
            db.add(
                SearchHistory(
                    user_id=user_id,
                    query_text=body.query_text,
                    route=body.route,
                    filters_json=body.filters,
                    data_version=version,
                )
            )

    async def clear(self, user_id):
        async with self.sessions.begin() as db:
            await db.execute(delete(SearchHistory).where(SearchHistory.user_id == user_id))
