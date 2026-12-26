# EduGraph · 高校知识图谱与可溯源问答

EduGraph 将高校目录、专业开设、历史录取和一分一段表放到同一个查询流程中。可以按学校所在地和考生生源地筛选高校，从问答结果点开对应的院校或专业录取记录，再按同一口径核对原表中的累计位次。

**技术栈** · Python 3.12 / FastAPI · Neo4j / Cypher · MySQL / SQLAlchemy / Alembic · Redis · Vue 3 / TypeScript / ECharts

![EduGraph 首页](docs/evidence/ui-refresh-home.png)

[查看高校筛选与目录页面截图](docs/evidence/ui-refresh-universities.png)

## 核心实现

| 模块 | 实现 |
| --- | --- |
| **自适应 GraphRAG** | 先识别意图和图谱实体。选校、专业交集和历史分数走参数化 Cypher 模板。描述性问题结合全文、BGE 向量召回和图邻居证据，再重排与生成。 |
| **证据核对** | 专业概念与各校开设实例分开建模，专业录取及培养资料绑定到具体学校。问答通过 SSE 展示检索和生成进度，最终引用可打开来源记录及关联子图。缺少必要条件时追问，资料覆盖不足时给出提示。 |
| **API 与数据** | Neo4j 存图谱和检索索引，MySQL 存账号、收藏和搜索历史，Redis 管理 Session、公共缓存及滑动窗口限流。公共缓存采用 Cache Aside、TTL 抖动和互斥回填。 |

## 本地验证结果

- **数据规模** · 本地历史快照包含 2,889 所高校、26,014 条专业开设实例、449 张一分一段表及 67,267 条检索证据。
- **检索评测** · Benchmark v3 的 120 道题中，有 116 道符合可比口径。在同时考查路由和证据的严格判定下，固定混合方案通过 12/116，自适应方案通过 72/116。补齐学校与本校专业资料的联合检索后，同一批题复测通过 85/116。
- **缓存压测** · Locust 本机对照中，10 并发用户轮询四类查询，预热 Redis 后接口整体 P95 从两轮的 46.59 / 42.72 ms 降到 25.91 / 25.18 ms。条件为单 FastAPI Worker、每轮约 30 秒。

检索分数反映这组历史问题上的证据命中和路由表现。开放问答质量仍待进一步人工复核，历史数据仅供查询和比较。

## 源码入口

- [问答路由与 API](backend/app/api/rag.py) · [自适应检索](backend/app/rag/optimized.py) · [结构化图查询](backend/app/rag/graph_ir.py)
- [Vue 问答页面](frontend/src/views/ChatView.vue) · [引用与证据展示](frontend/src/components/RagAnswerView.vue)
- [Redis 缓存](backend/app/services/cache.py) · [后端测试](backend/tests) · [压测脚本](loadtests/locustfile.py)

## 运行说明

仓库用于源码与功能展示。前端可用 Node.js 22.12+，在 `frontend/` 运行 `npm ci` 和 `npm run build`。后端依赖 Python 3.12 和 [Compose 数据库服务](compose.yaml)，配置项见 [.env.example](.env.example)。完整历史查询与问答需要自行准备授权数据、检索索引、本地模型权重及 LLM 配置。若需显示地图，可将有权使用的 GeoJSON 放在 `frontend/src/data/china-map.json`。
