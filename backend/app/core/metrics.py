"""轻量级进程内指标：只保存固定维度的计数和直方图，不保存实体/用户/查询文本。"""

import time
from collections import Counter
from contextvars import ContextVar

# 每个请求各自持有 Request ID；异步任务之间不会相互串号。
request_id_context: ContextVar[str] = ContextVar("request_id", default="background")
cache_outcomes: ContextVar[dict | None] = ContextVar("cache_outcomes", default=None)


class Metrics:
    def __init__(self):
        self.started = time.monotonic()
        self.counters = Counter()
        self.timings = {}

    def inc(self, name: str, count: int = 1):
        # 本应用单个事件循环内的同步更新不跨 await，无须为计数器再引入异步锁。
        self.counters[name] += count

    def observe(self, name: str, milliseconds: float):
        buckets = (1, 5, 10, 25, 50, 100, 500, 1000, 5000)
        row = self.timings.setdefault(name, {"count": 0, "sum_ms": 0.0, "max_ms": 0.0, "buckets": [0] * 10})
        row["count"] += 1
        row["sum_ms"] += milliseconds
        row["max_ms"] = max(row["max_ms"], milliseconds)
        index = next((i for i, upper in enumerate(buckets) if milliseconds <= upper), 9)
        row["buckets"][index] += 1

    def snapshot(self):
        # 返回拷贝，避免 HTTP 序列化期间引用被其他请求修改；多 Worker 只能看到当前进程。
        return {
            "uptime_seconds": round(time.monotonic() - self.started, 3),
            "aggregation": "current_process_only",
            "counters": dict(self.counters),
            "timings": {
                k: {**v, "buckets": list(v["buckets"]), "mean_ms": v["sum_ms"] / v["count"]}
                for k, v in self.timings.items()
            },
            "bucket_upper_ms": [1, 5, 10, 25, 50, 100, 500, 1000, 5000, "infinity"],
        }
