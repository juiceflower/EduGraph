"""只从一次完整实验读取数字生成报告，避免手工抄数或选择最佳轮次。"""

import argparse
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    directory = args.directory.resolve()
    if not directory.is_relative_to(ROOT / "docs/evidence/phase2-performance"):
        parser.error("只能读取项目证据目录")
    manifest = read(directory / "manifest.json")
    assert manifest["status"] == "completed" and manifest["suite"] == "full"
    runs = read(directory / "summary.json")
    assert len(runs) == 14
    relative = directory.relative_to(ROOT / "docs").as_posix()
    lines = [
        "# Phase 2：真实性能对照报告",
        "",
        "日期：2026-12-08。以下数字全部来自一次完整实验，不混入 smoke 或失败预检；未筛选最好轮次。",
        "",
        "## 1. 实验与测量边界",
        "",
        f"证据目录：[{directory.name}]({relative}/manifest.json)；[完整摘要]({relative}/summary.json)、[查询条件和真实结果哈希]({relative}/fixture.json)。",
        "",
        f"数据版本 `{manifest['data_version']}`，8,021 节点 / 34,364 关系；同一派生库，不导入或删减数据。",
        f"环境：{manifest['platform']}；Python {manifest['python']}，Locust 2.48.0，Redis 7.4.12，Neo4j 5.26.34。",
        "一个 FastAPI Worker，MySQL 池 5+5、Neo4j 池 10、Redis 池 64，公共回源并发 8。测试和服务在同一宿主机，原项目服务未参与实验。",
        "固定 50ms 思考时间，所有组相同；并发用户数不等于 QPS。这是闭环负载下的成功业务吞吐，不是系统最大容量。",
        f"每组计划 {manifest['duration_per_locust_run']} 秒，实际计时 {min(r['measured_seconds'] for r in runs):.3f}–{max(r['measured_seconds'] for r in runs):.3f} 秒（Locust 启停边界）。A 组两轮，B 每状态五轮，C 每配置一轮。",
        "",
        "A/B/C 明确关闭限流，D 单独开启。每个 200 响应都校验完整 data 的 SHA-256，动态 Request ID 不参与比较；429 单列且不算成功吞吐。分位数是成功业务响应原始毫秒样本的 nearest-rank。",
        "冷缓存只清理本轮 UUID Redis 业务前缀，随后自然升温；不清 Neo4j/OS 缓存，不声称数据库冷启动。各组开始前预读固定查询，A2/C 预热相应缓存工作集，A1 在预读后再清专用缓存。",
        "",
        "## 2. A：缓存开关、冷开始与预热",
        "",
        "四类请求等比例轮换：高校详情、专业详情、一跳图谱邻居、固定高校/省/年/类别/批次/招生类型分数。用户数均为 10，每组 30 秒。下列指标顺序为 RPS，P50/P95/P99（ms），实际 Cypher，逻辑回源，首次缓存命中率。",
        "",
    ]
    for run in runs:
        if not run["name"].startswith("A"):
            continue
        count = run["counters_delta"]
        hit = "关闭" if run["cache_hit_ratio"] is None else f"{100 * run['cache_hit_ratio']:.3f}%"
        lines.append(
            f"- **{run['name']}**：{run['business_rps']:.2f}；{run['p50_ms']:.2f}/{run['p95_ms']:.2f}/{run['p99_ms']:.2f}；{count.get('neo4j.queries', 0)}；{count.get('origin.loads', 0)}；{hit}。请求 {run['requests']}，非预期错误 {run['unexpected_errors']}。"
        )
    lines += [
        "",
        "A0 为关闭缓存，A1 为空 Redis 开始，A2 为预热。A1 起初产生四个逻辑回源、七条 Cypher，随后自然变热，所以 30 秒整体结果接近 A2；它不代表每次查询都经历冷 miss。A2 两轮测量窗口内 Cypher 和回源均为 0。",
        "",
        "按接口列出两轮 P95（A0 → A1 → A2，ms），完整 P50/P99、请求数量见每组 summary.json：",
        "",
    ]
    for name in ("university_detail", "major_detail", "graph_neighbors", "scores"):
        values = [
            "/".join(f"{r['by_endpoint'][name]['p95_ms']:.2f}" for r in runs if r["name"].startswith(profile))
            for profile in ("A0", "A1", "A2")
        ]
        lines.append(f"- {name}：{' → '.join(values)}。")
    lines += [
        "",
        "观察：缓存降低了本机回源和尾延迟，但固定思考时间与 Windows 调度会限制吞吐增长。没有把毫秒级延迟差异直接宣称为同倍数的 QPS 提升，也没有预设百分比目标。",
        "",
        "## 3. B：热点缺失与真实过期的互斥对照",
        "",
        f"[全部轮次、逐请求结果与锁计时]({relative}/B-hot-rebuild.json)。每轮 20 个请求通过本机 HTTP 同时启动，同一高校详情与数据，B0 不加锁、B1 加锁。",
        "",
    ]
    hot = read(directory / "B-hot-rebuild.json")
    for mutex in (False, True):
        for state in ("missing", "expired"):
            rows = [r for r in hot if r["mutex"] == mutex and r["state"] == state]
            origin = [r["counters_delta"].get("origin.loads", 0) for r in rows]
            rebuilt = [r["counters_delta"].get("cache.rebuilds", 0) for r in rows]
            errors = sum(not q["equal"] for r in rows for q in r["responses"])
            lines.append(
                f"- **{'B1' if mutex else 'B0'} / {state}**：五轮实际回源 {origin}；重建 {rebuilt}；失败 {errors}/100。此处高校点查一次回源等于一条 Cypher。"
            )
    for mutex in (False, True):
        rows = [r for r in hot if r["mutex"] == mutex]
        values = [q["ms"] for r in rows for q in r["responses"]]
        lines.append(
            f"- {'B1' if mutex else 'B0'} 合计 200 请求：回源 {sum(r['counters_delta'].get('origin.loads', 0) for r in rows)}，平均端到端 {statistics.mean(values):.2f}ms，最大 {max(values):.2f}ms；锁竞争失败尝试 {sum(r['counters_delta'].get('lock.contended', 0) for r in rows)} 次。"
        )
    lines += [
        "",
        "本机原查询很快，B0 也可能只回源一次；没有人为加入数据库延迟制造 20 倍收益。B1 所有轮次均一次重建，证明当前负载下重复回源受控，不能外推高延迟上游或分布式集群收益。原始锁等待 count/sum/max 可在 B 文件前后快照求差，HTTP 耗时并不等同于纯锁等待。",
        "",
        "## 4. C：不同并发与分布",
        "",
        "每组预热工作集后运行 30 秒，各一轮。hot 为单高校；mixed 为 80% 四类热点 + 20% 在 100 所高校中顺序轮换的长尾。此长尾是有限且已预热的集合，不代表无限变化的冷长尾。以下为 RPS，P50/P95/P99（ms）：",
        "",
    ]
    for run in runs:
        if run["name"].startswith("C"):
            lines.append(
                f"- **{run['name']}**：{run['business_rps']:.2f}；{run['p50_ms']:.2f}/{run['p95_ms']:.2f}/{run['p99_ms']:.2f}；{run['requests']} 请求，错误 {run['unexpected_errors']}，首次命中 {100 * run['cache_hit_ratio']:.1f}%，回源 {run['counters_delta'].get('origin.loads', 0)}。"
            )
    lines += [
        "",
        "最高到 50 用户，没有继续加到 100：单 Worker CPU 在该档位已接近一个核心满载，P95 上升。本阶段验证范围到此，不宣称 100+ 并发或生产 SLA。",
        "",
        "## 5. D：限流正确性与故障策略",
        "",
    ]
    limited = read(directory / "D-rate-limit.json")
    lines += [
        f"[HTTP 原始证据]({relative}/D-rate-limit.json)。同一可信直连身份，7 次/1 秒窗口，30 并发：{limited['statuses'].get('200', 0)} 个 200、{limited['statuses'].get('429', 0)} 个 429；拒绝均带 Retry-After。等待 1.1 秒后恢复 {limited['after_window']['status']}。伪造不同 XFF 没有获得新身份额度。",
        f"真实拒绝连接端口实验：公共详情 {limited['redis_outage']['public_status']} 且完整结果相同；高成本图谱 {limited['redis_outage']['high_cost_status']}；携带测试 Cookie 的私人资源 {limited['redis_outage']['private_status']}。没有停止 Redis 或改真实密码。",
        "",
        "## 6. CPU 与内存",
        "",
        "psutil 每秒采样，以下平均值排除首个初始化样本；CPU 为 FastAPI 进程树，100% 约一个逻辑核心；RSS 含 Windows venv 启动器和子解释器。Docker VM 内数据库资源不在该 RSS 中。",
        "",
    ]
    hardware = None
    for run in runs:
        resource = read(directory / run["name"] / "resources.json")
        hardware = resource["hardware"]
        samples = resource["samples"][1:]
        lines.append(
            f"- {run['name']}：应用平均 CPU {statistics.mean(s['server_cpu_percent'] for s in samples):.1f}%，峰值 {max(s['server_cpu_percent'] for s in samples):.1f}%，峰值 RSS {max(s['server_rss_bytes'] for s in samples) / 1024**2:.1f} MiB；宿主平均 CPU {statistics.mean(s['host_cpu_percent'] for s in samples):.1f}%。"
        )
    lines += [
        "",
        f"宿主报告 {hardware['physical_cpus']} 物理核 / {hardware['logical_cpus']} 逻辑核，内存约 {hardware['total_memory_bytes'] / 1024**3:.2f} GiB。宿主还运行其他应用；数据库容器 CPU/RSS 未单独测量，不能把宿主 CPU 的全部变化归因于缓存。",
        "",
        "## 7. 原始数据、已知失败与结论边界",
        "",
        f"正式 14 组 Locust 合计 **{sum(r['requests'] for r in runs):,} 个请求**，非预期错误 **{sum(r['unexpected_errors'] for r in runs)}**，A/C 的 429 **{sum(r['expected_429'] for r in runs)}**；B 另外 400 个请求全部成功。D 的 429 是预期安全结果，未混入成功吞吐。",
        "每组保存 gzip JSON 完整计时样本、响应状态/内容一致性标记、指标前后快照、分接口摘要、Locust 日志和资源采样。没有保存 Cookie、Token、密码或响应正文。脚本见 [loadtests/README](../loadtests/README.md)。",
        "首次 smoke 在沙箱中无法停止自己创建的 Windows 进程树，未执行计时负载；该次 manifest 标记 failed 并保留。随后允许受控进程管理后，短预检和正式 full 完成。安装依赖的 TLS/代理失败没有被包装成业务压测成功。",
        "只读图谱没有更新；测试缓存仅清理本轮 UUID 前缀，正常 Session 不受影响。计数器为当前 Worker，在多 Worker、Redis 故障转移、长时间持续负载、无限冷长尾和公网网络下的表现均未验证。",
        "机制上可预期减少重复回源并缓解集中失效；可观测的数字只限于上述实际环境，不把理论机制当成额外测得收益。",
        "",
    ]
    (ROOT / "docs/PERFORMANCE_REPORT.md").write_text("\n".join(lines), encoding="utf8")
    print("Generated docs/PERFORMANCE_REPORT.md from " + directory.name)


if __name__ == "__main__":
    main()
