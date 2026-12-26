<h1 align="center">EduGraph</h1>

<p align="center"><strong>高校知识图谱与可溯源问答</strong></p>

<p align="center">从筛选高校、查询专业录取记录，到在一分一段原表中核对历史位次。</p>

<p align="center"><code>Vue 3</code> · <code>TypeScript</code> · <code>FastAPI</code> · <code>Neo4j</code> · <code>MySQL</code> · <code>Redis</code></p>

<table>
  <tr>
    <td align="center" width="25%"><strong>2,889</strong><br>所高校</td>
    <td align="center" width="25%"><strong>26,014</strong><br>条专业开设实例</td>
    <td align="center" width="25%"><strong>449</strong><br>张一分一段表</td>
    <td align="center" width="25%"><strong>67,267</strong><br>条检索证据</td>
  </tr>
</table>

![EduGraph 首页，可按高校或专业进入检索](docs/evidence/ui-refresh-home.png)

<details>
<summary>展开高校检索页面</summary>

![高校检索页面，支持按省份、城市和院校属性筛选](docs/evidence/ui-refresh-universities.png)

</details>

## 一次可核对的查询

> 2021 年天津考生查天津中医药大学中医学的历史专业录取记录。选中本科批 A 段的 **643 分**记录后，可打开同年、同生源地、同科类、同层次的一分一段原表，核对累计位次 **5,330**。

学校所在地和考生生源地可以分别筛选。图谱将专业概念与各校的开设实例分开建模，录取分数和培养资料都跟随具体学校。问答页面通过 SSE 返回检索进度，答案引用可打开对应来源及关联子图。

## 检索架构

```mermaid
flowchart TD
    Q["用户问题"] --> R["意图识别与实体定位"]
    R -->|"选校、分数、专业交集"| C["参数化 Cypher 查询"]
    R -->|"校情、专业培养"| H["全文 + BGE 向量 + 图关系"]
    H --> B["证据筛选与重排"]
    C --> A["结构化结果与来源记录"]
    B --> G["生成回答与引用校验"]
    A --> U["Vue 问答页面"]
    G --> U
```

| 设计 | 实现 |
| --- | --- |
| 按问题类型选择检索路径 | 结构化问题查图谱字段，描述性问题结合全文、向量和图邻居证据。缺少关键条件时追问，资料缺失时提示覆盖范围。[检索服务](backend/app/rag/optimized.py) · [图查询](backend/app/rag/graph_ir.py) |
| 校情与本校专业资料联合检索 | 沿高校到专业开设实例的关系定位培养资料，分别展示学校简介和专业原文的引用。[校内证据检索](backend/app/rag/school_program.py) · [问答界面](frontend/src/components/RagAnswerView.vue) |
| 数据层与高频查询 | Neo4j 存图谱与索引，MySQL 存账号、收藏和搜索历史。Redis 管理会话、滑动窗口限流及 Cache Aside 缓存，以 TTL 抖动和互斥回填控制并发回源。[缓存](backend/app/services/cache.py) · [限流](backend/app/services/limiter.py) |

## 实测结果

| 指标 | 结果 | 测试口径 |
| --- | --- | --- |
| 检索严格通过 | 固定混合 **12/116** → 自适应 **72/116** → 联合检索改进后 **85/116** | 同一批可比题，同时检查路由与必需证据。末项为改动后复测。 |
| 复合题证据命中 | **0/12 → 12/12** | 同时找到学校简介和该校对应专业的培养资料。 |
| Redis 预热后的接口 P95 | **46.59 → 25.91 ms**<br>**42.72 → 25.18 ms** | Locust 本机两轮对照，单 FastAPI Worker、10 并发用户轮询四类接口，每轮约 30 秒。 |

数据来自本地历史快照。检索评测衡量题集上的路由与证据命中，开放问答质量仍待更广泛的人工复核。

[后端测试](backend/tests) · [Locust 压测脚本](loadtests/locustfile.py)

<details>
<summary>本地构建与数据依赖</summary>

前端需要 Node.js 22.12+。在 `frontend/` 运行 `npm ci` 和 `npm run build`。

后端使用 Python 3.12 与 Docker Compose。完整的历史查询和问答需要自行准备有权使用的数据、检索索引、本地模型权重及 LLM 配置。地图可使用放在 `frontend/src/data/china-map.json` 的授权 GeoJSON。

[Compose 服务](compose.yaml) · [环境变量模板](.env.example)

</details>
