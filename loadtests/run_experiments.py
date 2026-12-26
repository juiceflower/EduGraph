# ruff: noqa: E402
"""可重复的本机真实接口实验 A/B/C/D，后台子进程仅监听专用回环端口。

使用后端 Python 运行此脚本；Locust 在 loadtests/.venv 中独立运行。
只允许清理 eg:loadtest:<本轮 UUID>:...，不会触碰 Session、MySQL 或图谱数据。
"""

import argparse
import asyncio
import gzip
import hashlib
import json
import math
import os
import platform
import socket
import subprocess
import sys
import time
import uuid
from collections import Counter
from pathlib import Path

import httpx
from redis.asyncio import Redis

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.core.config import get_settings


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf8")
    ).hexdigest()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")


def percentile(values, q):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * q) - 1)] if ordered else None


def delta(before, after):
    return {k: after.get(k, 0) - before.get(k, 0) for k in set(before) | set(after)}


class Experiments:
    def __init__(self, args):
        self.args = args
        self.run_id = uuid.uuid4().hex
        self.prefix = "eg:loadtest:" + self.run_id
        self.cache_namespace = self.prefix + ":cache:c2"
        self.out = ROOT / "docs/evidence/phase2-performance" / (args.suite + "-" + self.run_id[:10])
        self.out.mkdir(parents=True)
        self.local = ROOT / ".runtime/phase2-loadtest" / self.run_id
        self.local.mkdir(parents=True)
        self.base = f"http://127.0.0.1:{args.port}"
        self.process = None
        self.handles = []
        self.settings = get_settings()
        self.redis = Redis(
            host=self.settings.redis_host,
            port=self.settings.redis_port,
            password=self.settings.redis_password.get_secret_value(),
            decode_responses=True,
        )
        self.fixture = None
        self.results = []

    async def clean_cache(self):
        # 防止参数错误扩大删除范围；只删除本进程生成的专用 UUID 前缀。
        assert self.cache_namespace.startswith("eg:loadtest:" + self.run_id + ":")
        async for key in self.redis.scan_iter(match=self.cache_namespace + ":*", count=100):
            await self.redis.delete(key)

    async def stop(self):
        if self.process and self.process.poll() is None:
            if os.name == "nt":
                # Windows venv 启动器可能有一个 base-python 子进程，按已创建的进程树停止。
                stopped = subprocess.run(
                    ["taskkill", "/PID", str(self.process.pid), "/T", "/F"], capture_output=True, check=False
                )
                if stopped.returncode and self.process.poll() is None:
                    raise PermissionError("无法停止自建压测进程，需要允许本机进程树管理")
            else:
                self.process.terminate()
            await asyncio.to_thread(self.process.wait, 10)
        self.process = None
        for handle in self.handles:
            handle.close()
        self.handles.clear()

    async def start(self, name, *, cache=True, mutex=True, rates=False, extra=None, outage=False):
        await self.stop()
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", self.args.port)) == 0:
                raise RuntimeError("实验端口已被占用，拒绝终止未知进程")
        env = dict(os.environ)
        env.update(
            {
                "EG_CACHE_ENABLED": str(cache).lower(),
                "EG_CACHE_MUTEX_ENABLED": str(mutex).lower(),
                "EG_RATE_LIMIT_ENABLED": str(rates).lower(),
                "EG_CACHE_NAMESPACE": self.cache_namespace,
                "EG_RATE_LIMIT_NAMESPACE": self.prefix + ":ratelimit",
                "NO_PROXY": "127.0.0.1,localhost",
                "PYTHONUTF8": "1",
            }
        )
        env.update(extra or {})
        self.handles = [
            (self.local / (name + ".out.log")).open("w", encoding="utf8"),
            (self.local / (name + ".err.log")).open("w", encoding="utf8"),
        ]
        self.process = subprocess.Popen(
            [
                str(ROOT / "backend/.venv/Scripts/python.exe"),
                "-m",
                "uvicorn",
                "app.main:app",
                "--app-dir",
                str(ROOT / "backend"),
                "--host",
                "127.0.0.1",
                "--port",
                str(self.args.port),
                "--workers",
                "1",
                "--no-access-log",
                "--no-proxy-headers",
            ],
            cwd=ROOT,
            env=env,
            stdout=self.handles[0],
            stderr=self.handles[1],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        deadline = time.monotonic() + 30
        async with httpx.AsyncClient(base_url=self.base, trust_env=False) as client:
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise RuntimeError("实验服务启动失败，请检查 .runtime/phase2-loadtest 日志")
                try:
                    response = await client.get("/health/live" if outage else "/health/ready", timeout=2)
                    if response.status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.2)
        raise RuntimeError("实验服务健康检查超时")

    async def metrics(self, client):
        result = await client.get("/internal/metrics")
        result.raise_for_status()
        return result.json()

    async def make_fixture(self):
        # 首先关闭缓存读取同一派生库，保存公开接口的真实返回哈希，后续逐响应校验。
        await self.start("fixture", cache=False)
        async with httpx.AsyncClient(base_url=self.base, timeout=20, trust_env=False) as client:

            async def get(path, params=None):
                response = await client.get(path, params=params)
                response.raise_for_status()
                return response.json()["data"]

            school = (await get("/api/v1/universities", {"q": "北京大学"}))["items"][0]
            major = (await get("/api/v1/majors", {"q": "计算机科学与技术"}))["items"][0]
            coverage = (await get("/api/v1/scores/coverage"))["items"]
            score = next(r for r in coverage if r["year"] == 2022)
            params = {
                k: score[k]
                for k in ("university_id", "province_id", "year", "category", "batch", "enrollment_type")
            }
            core = [
                {"name": "university_detail", "path": "/api/v1/universities/" + school["entity_id"]},
                {"name": "major_detail", "path": "/api/v1/majors/" + major["entity_id"]},
                {
                    "name": "graph_neighbors",
                    "path": "/api/v1/graph/neighbors",
                    "params": {"entity_id": school["entity_id"], "depth": 1, "relation": ""},
                },
                {"name": "scores", "path": "/api/v1/scores", "params": params},
            ]
            tail = []
            cursor = ""
            for _ in range(2):
                page = await get("/api/v1/universities", {"limit": 50, "cursor": cursor})
                tail.extend(
                    {"name": "tail_university_detail", "path": "/api/v1/universities/" + u["entity_id"]}
                    for u in page["items"]
                )
                cursor = page["next_cursor"]
            for case in core + tail:
                case["expected_hash"] = digest(await get(case["path"], case.get("params")))
            self.fixture = {"data_version": self.settings.data_version, "core": core, "tail": tail}
            save(self.out / "fixture.json", self.fixture)
        await self.stop()

    async def warm(self, client, tail=False):
        for case in self.fixture["core"] + (self.fixture["tail"] if tail else []):
            response = await client.get(case["path"], params=case.get("params"))
            assert response.status_code == 200 and digest(response.json()["data"]) == case["expected_hash"]

    async def locust(self, name, users, mode):
        output = self.out / name
        output.mkdir()
        env = dict(os.environ)
        env.update(
            {
                "EG_LOAD_FIXTURE": str(self.out / "fixture.json"),
                "EG_LOAD_OUTPUT": str(output),
                "EG_LOAD_MODE": mode,
                "EG_LOAD_SERVER_PID": str(self.process.pid),
                "NO_PROXY": "127.0.0.1,localhost",
                "PYTHONUTF8": "1",
            }
        )
        async with httpx.AsyncClient(base_url=self.base, timeout=20, trust_env=False) as client:
            before = await self.metrics(client)
            with (output / "locust.log").open("w", encoding="utf8") as log:
                process = subprocess.Popen(
                    [
                        str(ROOT / "loadtests/.venv/Scripts/python.exe"),
                        "-m",
                        "locust",
                        "-f",
                        str(ROOT / "loadtests/locustfile.py"),
                        "--headless",
                        "--host",
                        self.base,
                        "--users",
                        str(users),
                        "--spawn-rate",
                        "1000",
                        "--run-time",
                        str(self.args.duration) + "s",
                        "--stop-timeout",
                        "5",
                        "--only-summary",
                        "--exit-code-on-error",
                        "2",
                    ],
                    env=env,
                    cwd=ROOT,
                    stdout=log,
                    stderr=log,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                code = await asyncio.to_thread(process.wait, self.args.duration + 30)
            after = await self.metrics(client)
        save(output / "metrics_before.json", before)
        save(output / "metrics_after.json", after)
        if not (output / "samples.json.gz").exists():
            raise RuntimeError("Locust 未产生原始样本，请检查 " + str(output / "locust.log"))
        with gzip.open(output / "samples.json.gz", "rt", encoding="utf8") as file:
            rows = json.load(file)["rows"]
        timing = json.loads((output / "locust_summary.json").read_text(encoding="utf8"))
        valid = [row for row in rows if row[3] == 200 and row[4]]
        counts = delta(before["counters"], after["counters"])
        by_case = {}
        for case in sorted({row[1] for row in rows}):
            group = [r for r in rows if r[1] == case]
            success = [r[2] for r in group if r[3] == 200 and r[4]]
            by_case[case] = {
                "requests": len(group),
                "valid_200": len(success),
                "p50_ms": percentile(success, 0.5),
                "p95_ms": percentile(success, 0.95),
                "p99_ms": percentile(success, 0.99),
            }
        cache_reads = (
            counts.get("cache.initial_hit", 0)
            + counts.get("cache.miss", 0)
            + counts.get("cache.initial_negative_hit", 0)
        )
        summary = {
            "name": name,
            "users": users,
            "distribution": mode,
            "scheduled_seconds": self.args.duration,
            "measured_seconds": timing["elapsed_seconds"],
            "requests": len(rows),
            "valid_200": len(valid),
            "business_rps": len(valid) / timing["elapsed_seconds"],
            "p50_ms": percentile([r[2] for r in valid], 0.5),
            "p95_ms": percentile([r[2] for r in valid], 0.95),
            "p99_ms": percentile([r[2] for r in valid], 0.99),
            "expected_429": sum(r[3] == 429 for r in rows),
            "unexpected_errors": sum(r[3] != 429 and not (r[3] == 200 and r[4]) for r in rows),
            "error_ratio": 1 - len(valid) / max(1, len(rows)),
            "cache_hit_ratio": counts.get("cache.initial_hit", 0) / cache_reads if cache_reads else None,
            "counters_delta": counts,
            "by_endpoint": by_case,
            "locust_exit_code": code,
        }
        save(output / "summary.json", summary)
        self.results.append(summary)
        print(
            json.dumps(
                {
                    "run": name,
                    "requests": len(rows),
                    "rps": round(summary["business_rps"], 2),
                    "p95_ms": summary["p95_ms"],
                    "errors": summary["unexpected_errors"],
                },
                ensure_ascii=True,
            ),
            flush=True,
        )
        # 真实失败不抹掉原始样本；完整运行仍继续保存所有组，最终报告必须披露错误。
        return summary

    async def experiment_a(self):
        for repeat in range(self.args.repeats):
            for profile in ("A0", "A1", "A2"):
                name = f"{profile}-r{repeat + 1}"
                await self.start(name, cache=profile != "A0")
                async with httpx.AsyncClient(base_url=self.base, timeout=20, trust_env=False) as client:
                    await self.warm(client)
                if profile != "A2":
                    await self.clean_cache()
                await self.locust(name, self.args.a_users, "equal")

    async def experiment_b(self):
        result = []
        case = self.fixture["core"][0]
        for mutex in (False, True):
            await self.start("B1" if mutex else "B0", mutex=mutex)
            async with httpx.AsyncClient(
                base_url=self.base, timeout=20, trust_env=False, limits=httpx.Limits(max_connections=50)
            ) as client:
                for state in ("missing", "expired"):
                    for repeat in range(self.args.b_rounds):
                        await self.clean_cache()
                        if state == "expired":
                            await self.warm(client)
                            async for key in self.redis.scan_iter(
                                match=self.cache_namespace + ":*", count=100
                            ):
                                if not key.endswith(":lock"):
                                    await self.redis.pexpire(key, 40)
                            await asyncio.sleep(0.06)
                        before = await self.metrics(client)
                        barrier = asyncio.Event()

                        async def query(barrier=barrier):
                            await barrier.wait()
                            start = time.perf_counter()
                            response = await client.get(case["path"])
                            return {
                                "status": response.status_code,
                                "ms": (time.perf_counter() - start) * 1000,
                                "equal": response.status_code == 200
                                and digest(response.json()["data"]) == case["expected_hash"],
                            }

                        tasks = [asyncio.create_task(query()) for _ in range(self.args.b_users)]
                        barrier.set()
                        responses = await asyncio.gather(*tasks)
                        after = await self.metrics(client)
                        result.append(
                            {
                                "mutex": mutex,
                                "state": state,
                                "repeat": repeat + 1,
                                "users": self.args.b_users,
                                "responses": responses,
                                "counters_delta": delta(before["counters"], after["counters"]),
                                "lock_timing_before": before["timings"].get("lock.wait_ms"),
                                "lock_timing_after": after["timings"].get("lock.wait_ms"),
                            }
                        )
        save(self.out / "B-hot-rebuild.json", result)
        print("B: completed all missing/expired hotspot rounds", flush=True)

    async def experiment_c(self):
        for users in self.args.users:
            for mode in ("hot", "mixed"):
                name = f"C-{mode}-u{users}"
                await self.start(name)
                await self.clean_cache()
                async with httpx.AsyncClient(base_url=self.base, timeout=20, trust_env=False) as client:
                    await self.warm(client, tail=True)
                await self.locust(name, users, mode)

    async def experiment_d(self):
        await self.start(
            "D-limit", rates=True, extra={"EG_RATE_GRAPH_LIMIT": "7", "EG_RATE_WINDOW_SECONDS": "1"}
        )
        case = self.fixture["core"][2]
        async with httpx.AsyncClient(
            base_url=self.base, timeout=20, trust_env=False, limits=httpx.Limits(max_connections=40)
        ) as client:

            async def request(index):
                response = await client.get(
                    case["path"],
                    params=case["params"],
                    headers={"X-Forwarded-For": f"198.51.100.{index + 1}"},
                )
                return {"status": response.status_code, "retry_after": response.headers.get("Retry-After")}

            responses = await asyncio.gather(*(request(i) for i in range(30)))
            await asyncio.sleep(1.1)
            recovered = await request(0)
            measured = await self.metrics(client)
        result = {
            "quota": 7,
            "window_seconds": 1,
            "responses": responses,
            "statuses": dict(Counter(r["status"] for r in responses)),
            "after_window": recovered,
            "metrics": measured,
        }
        # 故障验证使用另起的实验服务连到真实拒绝连接端口，不停真实 Redis，不改密码。
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            await self.start(
                "D-outage", rates=True, extra={"EG_REDIS_PORT": str(reserved.getsockname()[1])}, outage=True
            )
            async with httpx.AsyncClient(base_url=self.base, timeout=20, trust_env=False) as client:
                public = await client.get(self.fixture["core"][0]["path"])
                high_cost = await client.get(case["path"], params=case["params"])
                private = await client.get(
                    "/api/v1/favorites", headers={"Cookie": "eg_session=phase2-outage-test-token"}
                )
                result["redis_outage"] = {
                    "public_status": public.status_code,
                    "public_result_equal": public.status_code == 200
                    and digest(public.json()["data"]) == self.fixture["core"][0]["expected_hash"],
                    "high_cost_status": high_cost.status_code,
                    "private_status": private.status_code,
                    "metrics": await self.metrics(client),
                }
        save(self.out / "D-rate-limit.json", result)
        assert result["statuses"] == {200: 7, 429: 23} and recovered["status"] == 200
        assert all(r["retry_after"] is not None for r in responses if r["status"] == 429)
        assert result["redis_outage"]["public_status"] == 200
        assert result["redis_outage"]["high_cost_status"] == result["redis_outage"]["private_status"] == 503
        print("D: 7 allowed / 23 rejected; window recovered; outage policies passed", flush=True)

    async def run(self):
        manifest = {
            "run_id": self.run_id,
            "suite": self.args.suite,
            "data_version": self.settings.data_version,
            "platform": platform.platform(),
            "python": platform.python_version(),
            "logical_cpus": os.cpu_count(),
            "application_workers": 1,
            "mysql_pool": [5, 5],
            "neo4j_pool": 10,
            "redis_pool": self.settings.redis_pool_size,
            "origin_concurrency": self.settings.origin_concurrency,
            "duration_per_locust_run": self.args.duration,
            "a_repeats": self.args.repeats,
            "a_users": self.args.a_users,
            "b_rounds_per_state": self.args.b_rounds,
            "c_users": self.args.users,
            "think_time_seconds": 0.05,
            "cold_definition": "only dedicated Redis business cache empty; OS and Neo4j cache not flushed",
            "distributions": {
                "equal": "four core cases round-robin",
                "hot": "one university detail",
                "mixed": "80% four core cases + 20% round-robin 100 other university details",
            },
            "rate_limit_in_A_B_C": False,
            "status": "running",
        }
        save(self.out / "manifest.json", manifest)
        print("Evidence directory: " + str(self.out), flush=True)
        try:
            await self.make_fixture()
            await self.experiment_a()
            await self.experiment_b()
            await self.experiment_c()
            await self.experiment_d()
            manifest["status"] = "completed"
        except BaseException as exc:
            manifest["status"] = "failed"
            manifest["error_type"] = type(exc).__name__
            raise
        finally:
            await self.stop()
            await self.clean_cache()
            async for key in self.redis.scan_iter(match=self.prefix + ":ratelimit:*", count=100):
                await self.redis.delete(key)
            await self.redis.aclose()
            save(self.out / "summary.json", self.results)
            save(self.out / "manifest.json", manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=["smoke", "full"], default="smoke")
    parser.add_argument("--duration", type=int, default=None)
    parser.add_argument("--port", type=int, default=8101)
    args = parser.parse_args()
    args.duration = args.duration or (30 if args.suite == "full" else 3)
    args.repeats = 2 if args.suite == "full" else 1
    args.a_users = 10 if args.suite == "full" else 3
    args.b_users = 20
    args.b_rounds = 5 if args.suite == "full" else 1
    args.users = [1, 10, 25, 50] if args.suite == "full" else [3]
    if args.duration < 1 or args.duration > 120 or not 8101 <= args.port <= 8120:
        parser.error("仅允许 1～120 秒单组时长和 8101～8120 专用端口")
    asyncio.run(Experiments(args).run())


if __name__ == "__main__":
    main()
