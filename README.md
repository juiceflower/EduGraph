<h1 align="center">EduGraph</h1>

<p align="center"><strong>面向高校与历史录取数据的 Adaptive GraphRAG</strong></p>

<p align="center">查高校、专业和历史录取，沿着答案中的引用核对原始记录。</p>

<p align="center"><code>Vue 3</code> · <code>TypeScript</code> · <code>FastAPI</code> · <code>Neo4j</code> · <code>MySQL</code> · <code>Redis</code></p>

<p align="center">
  <a href="#界面预览">界面预览</a> ·
  <a href="#检索架构">检索架构</a> ·
  <a href="#实测结果">实测结果</a>
</p>

<table>
  <tr>
    <td align="center" width="25%"><strong>2,889</strong><br>所高校</td>
    <td align="center" width="25%"><strong>26,014</strong><br>条专业开设实例</td>
    <td align="center" width="25%"><strong>449</strong><br>张一分一段表</td>
    <td align="center" width="25%"><strong>67,267</strong><br>条检索证据</td>
  </tr>
</table>

## 界面预览

点击截图查看原图。

<table>
  <tr>
    <td align="center" valign="top" width="50%">
      <a href="docs/evidence/portfolio/home.png"><img src="docs/evidence/portfolio/home.png" alt="EduGraph 首页与高校、专业搜索入口" width="100%"></a>
      <br><strong>项目首页</strong> · 高校与专业入口
    </td>
    <td align="center" valign="top" width="50%">
      <a href="docs/evidence/portfolio/rag-evidence.png"><img src="docs/evidence/portfolio/rag-evidence.png" alt="高校曾用名问答与地点来源抽屉" width="100%"></a>
      <br><strong>GraphRAG 问答</strong> · 点击引用核对原文
    </td>
  </tr>
  <tr>
    <td align="center" valign="top" width="50%">
      <a href="docs/evidence/portfolio/universities.png"><img src="docs/evidence/portfolio/universities.png" alt="按名称、地区与属性筛选的高校目录" width="100%"></a>
      <br><strong>高校检索</strong> · 地区与院校筛选
    </td>
    <td align="center" valign="top" width="50%">
      <a href="docs/evidence/portfolio/graph.png"><img src="docs/evidence/portfolio/graph.png" alt="以北京大学为中心的高校与学科知识图谱" width="100%"></a>
      <br><strong>知识图谱</strong> · 交互浏览节点与关系
    </td>
  </tr>
  <tr>
    <td align="center" valign="top" width="50%">
      <a href="docs/evidence/portfolio/admissions.png"><img src="docs/evidence/portfolio/admissions.png" alt="深色模式下带筛选条件的历史录取分数表" width="100%"></a>
      <br><strong>历史录取</strong> · 录取分数与位次
    </td>
    <td align="center" valign="top" width="50%">
      <a href="docs/evidence/portfolio/score-distribution.png"><img src="docs/evidence/portfolio/score-distribution.png" alt="深色模式下的一分一段记录与分数分布柱状图" width="100%"></a>
      <br><strong>一分一段表</strong> · 累计位次与分布图
    </td>
  </tr>
</table>

## 从问题到原始记录

| 用户怎么问 | EduGraph 怎么查 |
| --- | --- |
| **华南工学院现在叫什么，在哪座城市？** | 用校史片段追溯到华南理工大学，再引用该校目录核对广州。答案保留两条引用及各自的来源归属。 |
| **「交大」在哪？** | 展示候选并询问地区。补充「西安」后定位西安交通大学，再读取目录地点字段。 |
| **2021 年天津中医药大学中医学录取记录里，643 分对应多少位次？** | 从本科批 A 段的专业开设实例进入录取记录，用同年、同生源地、同科类、同层次的一分一段原表查到累计位次 **5,330**。缺少同口径表时提示缺表。 |

## 检索架构

```mermaid
flowchart TD
    Q["用户问题"] --> R["意图识别与实体定位"]
    R -->|"选校、录取、位次"| C["参数化 Cypher 与同口径表查询"]
    R -->|"校史、地点、校内培养"| E["校史原文 + 实体归属 + 目录字段"]
    R -->|"开放问答"| H["全文 + BGE 向量 + 图关系"]
    C --> A["带来源的结构化回答"]
    E --> A
    H --> G["重排、生成与引用校验"]
    A --> U["SSE 问答 · 来源记录与子图"]
    G --> U
```

| 设计 | 实现 |
| --- | --- |
| 查询条件与证据归属 | 地点和生源地独立解析。录取记录绑定到具体的专业开设实例，避免在同名专业间串用数据。校史反查核对更名、合并与源流关系，并单独引用现校目录。[图查询](backend/app/rag/graph_ir.py) · [地点与校史检索](backend/app/rag/school_location.py) |
| 自适应路由与来源展示 | 结构化路径直接返回可查字段。开放问题结合全文、向量和图邻居证据。学校简介和本校培养资料分别取证，前端可从引用打开来源及子图。[检索服务](backend/app/rag/optimized.py) · [校内证据检索](backend/app/rag/school_program.py) · [问答界面](frontend/src/components/RagAnswerView.vue) |
| 数据层与并发回源 | Neo4j 存图谱与检索索引，MySQL 存账号、收藏和搜索历史。Redis 管理会话、滑动窗口限流及 Cache Aside 缓存，利用 TTL 抖动和互斥回填控制并发回源。[缓存](backend/app/services/cache.py) · [限流](backend/app/services/limiter.py) |

## 实测结果

| 指标 | 结果 | 测试口径 |
| --- | --- | --- |
| Benchmark v3 检索回归 | **12/116 → 72/116 → 85/116 → 116/116** | 固定混合、自适应、校内联合检索、地点与校名改进。比较 116 道可比题的路由与必需证据，单列 4 道跨录取层次的标注案例。 |
| 地点与校名新问法 | **11/27 → 27/27** | 新增城市、曾用名、简称和歧义场景。校史题核对校史与地点两类证据的归属。 |
| 真实 SSE 问答复测 | **3/12 → 11/12** | 另一组 12 道冻结问法，检查关键内容与必要引用。同一组中云端生成从 **7 次降至 2 次**。 |
| Redis 预热后的接口 P95 | **46.59 → 25.91 ms**<br>**42.72 → 25.18 ms** | Locust 本机两轮对照，单 FastAPI Worker、10 并发用户轮询四类接口，每轮约 30 秒。 |

评测使用同一份本地历史快照对照。真实问答复测中剩余的一道失败案例是「先问课程，再问校情」的复合问法，系统截错专业名并漏引培养资料。开放问答质量仍待更广泛的人工复核。

[后端测试](backend/tests) · [Locust 压测脚本](loadtests/locustfile.py)

<details>
<summary>本地构建与数据依赖</summary>

前端需要 Node.js 22.12+。在 `frontend/` 运行 `npm ci` 和 `npm run build`。

后端使用 Python 3.12 与 Docker Compose。完整的历史查询和问答需要自行准备有权使用的数据、检索索引、本地模型权重及 LLM 配置。地图可使用放在 `frontend/src/data/china-map.json` 的授权 GeoJSON。

[Compose 服务](compose.yaml) · [环境变量模板](.env.example)

</details>
