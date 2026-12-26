from sqlalchemy import select

from app.models import AppUser


class AuthRepository:
    def __init__(self, session):
        self.db = session

    async def by_name(self, username):
        return await self.db.scalar(select(AppUser).where(AppUser.username == username))

    async def by_id(self, identifier):
        return await self.db.get(AppUser, identifier)

    async def create(self, username, email, password_hash):
        user = AppUser(username=username, email=email, password_hash=password_hash)
        self.db.add(user)
        await self.db.flush()
        return user
