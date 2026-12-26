# EduGraph 本机性能实验

该目录使用成熟的 Locust 发送真实 HTTP 请求，复用现有数据和接口，不创建静态假响应、不写图谱、不导入账号。

## 安装与运行

先启动 EduGraph 三个独立数据库。本机依赖已装在 `loadtests/.venv/`；它与 `backend/.venv/` 分离，不会升级后端依赖。首次安装：

在项目根目录执行：

```powershell
& .\backend\.venv\Scripts\python.exe -m venv loadtests/.venv
& .\loadtests\.venv\Scripts\python.exe -m pip install -r loadtests/requirements.lock
```

`requirements.lock` 为 Windows/Python 3.12 实测环境的完整精确版本清单；后端原哈希锁文件不变。官方 PyPI 本次连续出现 TLS/代理失败，安装时改用了清华 HTTPS PyPI 镜像，保留证书校验。

```powershell
# 短时脚本与连通性预检，不用于正式性能结论
& .\backend\.venv\Scripts\python.exe loadtests/run_experiments.py --suite smoke
# 完整 A/B/C/D；A 两轮，每组约 30 秒，B 每状态五轮，C 最高 50 用户
& .\backend\.venv\Scripts\python.exe loadtests/run_experiments.py --suite full
```

专用端口默认 8101，可用 `--port 8102`（只允许 8101–8120）。脚本遇到占用端口直接失败，不终止未知进程。它只停止自己创建的进程树；在受限沙箱运行时需要允许本机子进程管理。8100 正常应用可以保持空闲运行，压测期间不要并行进行导入、其他压测或浏览器验收。

本机 Windows 的 venv python.exe 是启动器，实际监听由子解释器承担，因此结束实验需要停止完整自建进程树。异常被拒绝时先查看 `.runtime/phase2-loadtest/<run_id>/` 日志并核实归属，不要批量结束所有 Python 进程。

## 实验口径

- **A0**：关闭公共缓存；**A1**：启用缓存、开始时清空本轮专用缓存；**A2**：启用缓存并预热四种接口。高校详情、专业详情、一跳图谱、精确历史分数按相同顺序轮换，10 用户，两轮，每组 30 秒。
- **B0/B1**：同一个高校详情冷 Key，20 请求同时开始，关闭/开启互斥；分别测缺失与真实 TTL 到期，每状态五轮。记录每次响应、逻辑回源、实际 Cypher、重建次数和锁等待。
- **C**：预热工作集，1/10/25/50 用户，各测单热点和 80% 四种热点 + 20% 顺序轮换 100 所高校详情。每组 30 秒。
- **D**：真实图谱接口设置 7 次/1 秒，30 并发共享直连身份；校验 7 个 200、23 个 429、Retry-After 和窗口恢复。另起故障实验进程连拒绝连接端口，校验公共降级和高成本/认证失败关闭。

A/B/C 的限流明确关闭，D 单独开启。关闭缓存仍使用相同 Service、Repository、Worker 和池/回源并发上限，不通过减少返回字段提高成绩。fixture 从关闭缓存的真实 API 生成，逐响应校验 data 的 SHA-256；动态 Request ID 不参与哈希。

固定 50ms 思考时间，用户数不等于 QPS，也不能由该实验推算系统极限吞吐。Locust 的实际窗口略受进程启动、用户拉起和停止影响，原始结果同时记录计划 30 秒与实际计时；分位数按成功业务响应的原始毫秒值计算。429 单列，不算成功吞吐；其他非 200、结果哈希不一致或传输异常计入非预期错误。

冷只指 Redis 业务缓存开始为空，之后会自然升温；**不是每个请求都强制冷缓存**，也没有清 Neo4j page cache、OS 文件缓存或重启数据库。测试在同一台机器、相同数据版本运行，其他宿主应用仍可能造成噪声。

## 数据安全与输出

每轮生成 `eg:loadtest:<随机 UUID>:cache:c2:*`，结束后仅 SCAN/删除该前缀及本轮限流前缀，不执行 FLUSHALL/FLUSHDB，不触碰 `eg:v1:session:*`。应用配置只通过新实验子进程环境变量设置，不覆盖根 `.env`。数据版本不变，数据库为只读查询。

证据位于 `docs/evidence/phase2-performance/<suite>-<id>/`：

- `manifest.json`：条件、环境、运行状态；failed/smoke 不混入正式结果。
- `fixture.json`：公开实体 ID、查询条件与真实结果哈希。
- 每组 `samples.json.gz`：完整计时样本（列名在 JSON 内），无 Cookie、Token、响应正文或私人问题。
- 每组 `metrics_before/after.json`、`summary.json`、`locust_summary.json`、`resources.json`、`locust.log`。
- `B-hot-rebuild.json` 与 `D-rate-limit.json`：所有轮次，不只保留最好结果。

资源采样含宿主 CPU/内存、FastAPI 进程树 CPU/RSS、Locust CPU。CPU 百分比基于 psutil，进程值可能超过一个逻辑核心的 100%；数据库运行在 Docker VM 内，其资源不包含在 FastAPI RSS 中，不能冒充数据库资源测量。

读取压缩样本可使用 Python 的 `gzip.open(path,'rt',encoding='utf8')` + `json.load`。压测工具不属于应用运行依赖；日常双击启动项目无需安装或启动 Locust。
