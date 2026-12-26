"""Minimal provider contracts and explicit HTTP adapters; no RAG implementation."""

import asyncio
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from app.core.config import Settings


class LLM(Protocol):
    async def complete(self, prompt: str) -> str: ...


class Embedding(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class Rerank(Protocol):
    async def rank(self, query: str, documents: list[str]) -> list[dict]: ...


class ProviderNotConfigured(Exception):
    pass


@dataclass(frozen=True)
class ProviderConfig:
    kind: str
    base_url: str
    model: str
    api_key: str = field(repr=False)
    timeout: float

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.model and self.api_key)


def provider_configs(settings: Settings) -> list[ProviderConfig]:
    return [
        ProviderConfig(
            kind,
            getattr(settings, kind + "_base_url"),
            getattr(settings, kind + "_model"),
            getattr(settings, kind + "_api_key").get_secret_value(),
            settings.provider_timeout_seconds,
        )
        for kind in ("llm", "embedding", "rerank")
    ]


class HTTPModelProvider:
    """LLM/Embedding use OpenAI-compatible endpoints; Rerank uses /rerank.

    This does not claim every vendor supports all three protocols. No automatic
    retries of paid calls. HTTP errors must never echo response bodies/credentials.
    """

    def __init__(self, config: ProviderConfig, client: httpx.AsyncClient):
        self.config, self.client = config, client

    async def _post(self, path: str, payload: dict) -> dict:
        if not self.config.configured:
            raise ProviderNotConfigured(self.config.kind)
        result = await self.client.post(
            self.config.base_url.rstrip("/") + path,
            json=payload,
            headers={"Authorization": "Bearer " + self.config.api_key},
            timeout=self.config.timeout,
        )
        result.raise_for_status()
        return result.json()

    async def complete(self, prompt: str) -> str:
        body = await self._post(
            "/chat/completions",
            {"model": self.config.model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 8},
        )
        return body["choices"][0]["message"]["content"]

    async def generate(self, messages: list[dict], max_tokens: int, options: dict | None = None) -> dict:
        """正式生成契约复用同一异步客户端；仅连接建立失败重试一次。

        读取超时/服务端错误可能已产生费用，因此不自动重发生成请求。
        """
        payload = {
            "model": self.config.model,
            "messages": messages,
            "max_tokens": max_tokens,
            **(options or {}),
        }
        for attempt in range(2):
            try:
                return await self._post("/chat/completions", payload)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if attempt:
                    raise
                await asyncio.sleep(0.1)

    async def stream_generate(
        self, messages: list[dict], max_tokens: int, options: dict | None = None
    ):
        """OpenAI 兼容 SSE 流式生成；仅连接建立失败重试一次，不泄露上游错误正文或凭据。"""
        if not self.config.configured:
            raise ProviderNotConfigured(self.config.kind)
        import json

        payload = {
            "model": self.config.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "stream": True,
            **(options or {}),
        }
        url = self.config.base_url.rstrip("/") + "/chat/completions"
        headers = {"Authorization": "Bearer " + self.config.api_key}
        stream_timeout = httpx.Timeout(connect=10.0, read=max(45.0, self.config.timeout), write=10.0, pool=10.0)
        for attempt in range(2):
            try:
                async with self.client.stream(
                    "POST", url, json=payload, headers=headers, timeout=stream_timeout
                ) as response:
                    response.raise_for_status()
                    usage: dict = {}
                    finish_reason: str | None = None
                    async for line in response.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if raw == "[DONE]":
                            break
                        try:
                            chunk = json.loads(raw)
                        except ValueError:
                            continue
                        if isinstance(chunk.get("usage"), dict):
                            usage.update(chunk["usage"])
                        choices = chunk.get("choices") or []
                        if choices:
                            delta = choices[0].get("delta") or {}
                            text = delta.get("content") or ""
                            if choices[0].get("finish_reason"):
                                finish_reason = choices[0]["finish_reason"]
                            if text:
                                yield {"type": "delta", "text": text}
                    usage["finish_reason"] = finish_reason
                    yield {"type": "meta", "usage": usage}
                    return
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if attempt:
                    raise
                await asyncio.sleep(0.1)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        body = await self._post("/embeddings", {"model": self.config.model, "input": texts})
        data = sorted(body["data"], key=lambda r: r["index"])
        return [r["embedding"] for r in data]

    async def rank(self, query: str, documents: list[str]) -> list[dict]:
        body = await self._post(
            "/rerank",
            {
                "model": self.config.model,
                "query": query,
                "documents": documents,
                "top_n": min(2, len(documents)),
            },
        )
        return body["results"]
