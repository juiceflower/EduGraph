"""Independent retrieval deadlines, circuit breakers, and rank-based fusion."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx
from fastapi import HTTPException
from neo4j.exceptions import DriverError, Neo4jError

from app.core.errors import DependencyUnavailable
from app.core.metrics import Metrics

logger = logging.getLogger("edugraph")
UNAVAILABLE = frozenset({"timeout", "error", "circuit_open"})
CHANNEL_ERRORS = (
    DependencyUnavailable, DriverError, Neo4jError, httpx.HTTPError,
    ImportError, OSError, RuntimeError, ValueError,
)


@dataclass
class Circuit:
    failures: int = 0
    retry_at: float = 0.0
    probing: bool = False
    generation: int = 0


class RetrievalChannels:
    def __init__(self, metrics: Metrics, failure_limit: int, cooldown: float):
        self.metrics = metrics
        self.failure_limit = failure_limit
        self.cooldown = cooldown
        self.circuits: dict[str, Circuit] = {}

    async def run[T](
        self, name: str, operation: Callable[[], Awaitable[T]], timeout: float, *, breaker: bool = True
    ) -> tuple[T | None, dict]:
        start = time.monotonic()
        circuit = self.circuits.setdefault(name, Circuit()) if breaker else Circuit()
        if circuit.retry_at > start or circuit.probing:
            self.metrics.inc(f"rag.channel.{name}.circuit_open")
            return None, {"status": "circuit_open", "elapsed_ms": 0.0}

        probe = bool(circuit.retry_at)
        circuit.probing = probe
        generation = circuit.generation
        value, status, error = None, "ok", None
        try:
            async with asyncio.timeout(timeout):
                value = await operation()
            status = "ok" if value else "empty"
        except (TimeoutError, *CHANNEL_ERRORS, HTTPException) as exc:
            if isinstance(exc, HTTPException) and exc.status_code < 500:
                raise
            status = "timeout" if isinstance(exc, (TimeoutError, httpx.TimeoutException)) else "error"
            error = type(exc).__name__
            logger.warning("rag_channel_failed", extra={"channel": name, "error_type": error})
        finally:
            if probe:
                circuit.probing = False

        if circuit.generation == generation:
            if status in UNAVAILABLE:
                circuit.failures += 1
                if probe or circuit.failures >= self.failure_limit:
                    circuit.retry_at = time.monotonic() + self.cooldown
                    circuit.generation += 1
            else:
                circuit.failures = 0
                circuit.retry_at = 0.0
                if probe:
                    circuit.generation += 1

        elapsed_ms = round((time.monotonic() - start) * 1000, 2)
        self.metrics.inc(f"rag.channel.{name}.{status}")
        self.metrics.observe(f"rag.channel.{name}.ms", elapsed_ms)
        return value, {"status": status, "elapsed_ms": elapsed_ms, "error_type": error}


def record_channel(trace: dict, name: str, report: dict) -> None:
    trace.setdefault("channel_runs", []).append({"channel": name, **report})
    if report["status"] in UNAVAILABLE:
        trace["degraded_reasons"].append(f"{name}:{report['status']}")


def weighted_rrf(
    channels: dict[str, list[str]], weights: dict[str, float], k: int
) -> tuple[list[str], dict[str, float], dict[str, dict[str, int]]]:
    active = {name: weights[name] for name, ids in channels.items() if ids and weights[name] > 0}
    total = sum(active.values())
    active = {name: weight / total for name, weight in active.items()}
    scores: dict[str, float] = {}
    ranks: dict[str, dict[str, int]] = {}
    for name, weight in active.items():
        for rank, identifier in enumerate(dict.fromkeys(channels[name]), 1):
            scores[identifier] = scores.get(identifier, 0.0) + weight / (k + rank)
            ranks.setdefault(identifier, {})[name] = rank
    return sorted(scores, key=lambda key: (-scores[key], key)), active, ranks
