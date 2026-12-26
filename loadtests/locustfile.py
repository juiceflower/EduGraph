"""真实 HTTP 负载：确定性的请求分布、逐响应结果校验和原始计时证据。

运行入口使用 run_experiments.py；不创建用户、不写业务表、不携带 Session。
"""

import gzip
import hashlib
import json
import os
import time
from collections import Counter
from pathlib import Path

import gevent
import psutil
from locust import HttpUser, constant, events, task

FIXTURE = json.loads(Path(os.environ["EG_LOAD_FIXTURE"]).read_text(encoding="utf8"))
OUT = Path(os.environ["EG_LOAD_OUTPUT"])
MODE = os.environ.get("EG_LOAD_MODE", "equal")
samples = []
cursor = 0
started = 0.0
statuses = Counter()
resource_samples = []
sampling = None


def sample_resources():
    """仅测宿主机和应用进程树；Docker VM 内数据库 CPU 不冒充为该值。"""
    server = psutil.Process(int(os.environ["EG_LOAD_SERVER_PID"]))
    client = psutil.Process()
    tracked = {}
    while True:
        try:
            processes = [server] + server.children(recursive=True)
            cpu = rss = 0
            for process in processes:
                if process.pid not in tracked:
                    tracked[process.pid] = process
                    process.cpu_percent()
                cpu += tracked[process.pid].cpu_percent()
                rss += process.memory_info().rss
            resource_samples.append(
                {
                    "elapsed_seconds": time.monotonic() - started,
                    "server_cpu_percent": cpu,
                    "server_rss_bytes": rss,
                    "locust_cpu_percent": client.cpu_percent(),
                    "host_cpu_percent": psutil.cpu_percent(),
                    "host_memory_percent": psutil.virtual_memory().percent,
                }
            )
        except psutil.Error:
            pass
        gevent.sleep(1)


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf8")
    ).hexdigest()


@events.test_start.add_listener
def start(environment, **kwargs):
    global started, sampling
    started = time.monotonic()
    sampling = gevent.spawn(sample_resources)


@events.request.add_listener
def record(request_type, name, response_time, response_length, exception, response=None, **kwargs):
    # 不保存请求体、Cookie、Token 或响应正文；原始样本仅含计时、业务类型和状态。
    code = response.status_code if response is not None else 0
    statuses[str(code)] += 1
    samples.append(
        [round(time.monotonic() - started, 6), name, round(response_time, 6), code, exception is None]
    )


@events.quitting.add_listener
def finish(environment, **kwargs):
    if sampling:
        sampling.kill()
    OUT.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT / "samples.json.gz", "wt", encoding="utf8") as stream:
        json.dump(
            {
                "columns": ["elapsed_seconds", "case", "latency_ms", "http_status", "valid_result"],
                "rows": samples,
            },
            stream,
        )
    result = {
        "elapsed_seconds": time.monotonic() - started,
        "requests": len(samples),
        "statuses": dict(statuses),
        "locust_failures": environment.stats.total.num_failures,
        "by_endpoint": [entry.to_dict() for entry in environment.stats.entries.values()],
    }
    (OUT / "locust_summary.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    (OUT / "resources.json").write_text(
        json.dumps(
            {
                "samples": resource_samples,
                "hardware": {
                    "logical_cpus": psutil.cpu_count(),
                    "physical_cpus": psutil.cpu_count(logical=False),
                    "total_memory_bytes": psutil.virtual_memory().total,
                },
            },
            indent=2,
        ),
        encoding="utf8",
    )


class CatalogUser(HttpUser):
    # 固定 50ms 思考时间；所有对照组相同。并发用户数因此不等同于 QPS。
    wait_time = constant(0.05)

    @task
    def query(self):
        global cursor
        # 请求选择过程中没有 yield，单 Locust 进程下序号不会竞争。
        position = cursor
        cursor += 1
        if MODE == "hot":
            case = FIXTURE["core"][0]
        elif MODE == "mixed":
            # 80% 固定热点（四类接口轮换）、20% 顺序长尾（不同高校详情）；可复现且无随机挑优。
            case = (
                FIXTURE["tail"][(position // 5) % len(FIXTURE["tail"])]
                if position % 5 == 4
                else FIXTURE["core"][position % 4]
            )
        else:
            case = FIXTURE["core"][position % len(FIXTURE["core"])]
        with self.client.get(
            case["path"], params=case.get("params"), name=case["name"], catch_response=True, timeout=15
        ) as response:
            if response.status_code == 429:
                response.failure("expected_rate_limit_429")
            elif response.status_code != 200:
                response.failure(f"http_{response.status_code}")
            else:
                try:
                    if digest(response.json()["data"]) != case["expected_hash"]:
                        response.failure("business_result_mismatch")
                except (ValueError, KeyError):
                    response.failure("invalid_response_envelope")
