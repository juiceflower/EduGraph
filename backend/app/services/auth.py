import asyncio
import hashlib
import json
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException, Request
from redis.exceptions import RedisError
from sqlalchemy.exc import IntegrityError

from app.core.errors import DependencyUnavailable
from app.repositories.auth import AuthRepository

hasher = PasswordHasher()
hash_slots = asyncio.Semaphore(4)
COOKIE = "eg_session"
TTL = 86400


def session_key(token: str) -> str:
    return "eg:v1:session:" + hashlib.sha256(token.encode()).hexdigest()


class AuthService:
    def __init__(self, resources):
        self.r = resources

    async def register(self, username, email, password):
        async with hash_slots:
            hashed = await asyncio.to_thread(hasher.hash, password)
        try:
            async with self.r.sessions.begin() as db:
                user = await AuthRepository(db).create(username, email, hashed)
                return {"id": str(user.id), "username": user.username, "email": user.email}
        except IntegrityError as exc:
            raise HTTPException(409, "用户名或邮箱已注册") from exc

    async def login(self, username, password, old_token):
        async with self.r.sessions() as db:
            user = await AuthRepository(db).by_name(username)
        if not user or user.status != "active":
            raise HTTPException(401, "用户名或密码错误")
        try:
            async with hash_slots:
                await asyncio.to_thread(hasher.verify, user.password_hash, password)
        except (VerificationError, InvalidHashError) as exc:
            raise HTTPException(401, "用户名或密码错误") from exc
        token = secrets.token_urlsafe(32)
        try:
            async with self.r.redis.pipeline(transaction=True) as pipe:
                if old_token:
                    pipe.delete(session_key(old_token))
                pipe.set(session_key(token), json.dumps({"user_id": user.id}), ex=TTL)
                await pipe.execute()
        except RedisError as exc:
            raise DependencyUnavailable("redis") from exc
        return token, {"id": str(user.id), "username": user.username, "email": user.email}

    async def current(self, token):
        if not token or len(token) > 128:
            raise HTTPException(401, "请先登录")
        try:
            raw = await self.r.redis.get(session_key(token))
        except RedisError as exc:
            raise DependencyUnavailable("redis") from exc
        if not raw:
            raise HTTPException(401, "登录已失效")
        async with self.r.sessions() as db:
            user = await AuthRepository(db).by_id(json.loads(raw)["user_id"])
        if not user or user.status != "active":
            raise HTTPException(401, "登录已失效")
        return user


async def current_user(request: Request):
    return await AuthService(request.app.state.resources).current(request.cookies.get(COOKIE))
