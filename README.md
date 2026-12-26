<p align="center">
  <img src="docs/evidence/portfolio/cover.png" alt="EduGraph · 高校知识图谱与可溯源问答" width="100%">
</p>

<p align="center"><strong>高校知识图谱与可溯源问答</strong></p>
<p align="center">从高校和专业检索，到历史录取与位次核对，每一步都能回到来源记录。</p>

<p align="center">
  <strong>2,889</strong> 所高校&emsp;·&emsp;
  <strong>26,014</strong> 条专业开设实例&emsp;·&emsp;
  <strong>449</strong> 张一分一段表&emsp;·&emsp;
  <strong>67,267</strong> 条检索证据
</p>

<p align="center">
  <a href="#界面预览">界面预览</a>&emsp;
  <a href="#检索架构">检索架构</a>&emsp;
  <a href="#实测结果">实测结果</a>
</p>

## 界面预览

<p align="center">
  <a href="docs/evidence/portfolio/home.png"><img src="docs/evidence/portfolio/home.png" alt="项目首页，包含高校与专业搜索入口" width="48%"></a>
  &nbsp;
  <a href="docs/evidence/portfolio/rag-evidence.png"><img src="docs/evidence/portfolio/rag-evidence.png" alt="GraphRAG 问答，通过引用打开高校所在地记录" width="48%"></a>
  <br><sub>项目首页&emsp;·&emsp;GraphRAG 问答与引用</sub>
</p>

<p align="center">
  <a href="docs/evidence/portfolio/universities.png"><img src="docs/evidence/portfolio/universities.png" alt="高校目录，支持按名称、地区与属性筛选" width="48%"></a>
  &nbsp;
  <a href="docs/evidence/portfolio/graph.png"><img src="docs/evidence/portfolio/graph.png" alt="以北京大学为中心的高校与学科知识图谱" width="48%"></a>
  <br><sub>高校检索&emsp;·&emsp;知识图谱探索</sub>
</p>

<p align="center">
  <a href="docs/evidence/portfolio/admissions.png"><img src="docs/evidence/portfolio/admissions.png" alt="历史录取分数表及筛选条件" width="48%"></a>
  &nbsp;
  <a href="docs/evidence/portfolio/score-distribution.png"><img src="docs/evidence/portfolio/score-distribution.png" alt="一分一段记录及分数分布柱状图" width="48%"></a>
  <br><sub>历史录取&emsp;·&emsp;一分一段分布</sub>
</p>

## 从问题到原始记录

> **「华南工学院现在叫什么，在哪座城市？」**
>
> 校史片段将曾用名关联到华南理工大学，现校目录记录则支持「广州」。UI 逐条提供引用，方便分别核对校史和地点。

- **简称消歧。** 问「交大在哪」时，系统会列出候选。补充「西安」后，才按西安交通大学的目录核对地点。
- **历史位次核对。** 查询天津中医药大学中医学 2021 年在天津的本科批 A 段录取时，可从 **643 分**的录取记录跳到同科类、同层次的一分一段原表，核对累计位次 **5,330**。

## 检索架构

```mermaid
flowchart TD
    Q["用户问题"] --> R["意图识别与实体定位"]
    R -->|"选校、录取、位次"| C["参数化 Cypher 与同口径表查询"]
    R -->|"校史、地点、校内培养"| E["校史原文 · 实体归属 · 目录字段"]
    R -->|"开放问答"| H["全文召回 · BGE 向量 · 图关系"]
    C --> A["带来源的结构化回答"]
    E --> A
    H --> G["重排 · 生成 · 引用校验"]
    A --> U["SSE 问答 · 来源记录与子图"]
    G --> U
```

- **Adaptive GraphRAG。** 结构化查询直接返回可核对字段。开放问题合并全文、向量与图邻居证据，重排后生成回答并校验引用。 [检索服务](backend/app/rag/optimized.py) · [引用校验](backend/app/rag/grounding.py)
- **按实体限定证据。** 校史反查校验更名、合并与源流关系。专业录取绑定到具体高校的开设实例，生源地与学校所在地分别解析。 [校史检索](backend/app/rag/school_location.py) · [图查询](backend/app/rag/graph_ir.py)
- **服务分层。** Vue 3 与 TypeScript 展示回答和 ECharts 子图，FastAPI 通过 SSE 推送问答。Neo4j 保存图谱与索引，MySQL 保存账号与收藏，Redis 负责缓存、会话和限流。 [问答组件](frontend/src/components/RagAnswerView.vue) · [缓存与回源](backend/app/services/cache.py)

## 实测结果

- **116/116 · 检索回归。** Benchmark v3 可比题严格通过数从固定混合的 12/116，经自适应检索和校内联合检索，提升到 116/116。判定同时检查路由与必需证据，4 道跨录取层次的标注案例单列。
- **3/12 → 11/12 · 真实问答复测。** 另一组冻结问法检查 SSE 回答的关键内容与必要引用。云端生成从 7 次降至 2 次。仍有一道复合问题因截错专业名而漏引培养资料。
- **46.59 → 25.91 ms · 缓存 P95。** 另一轮为 42.72 → 25.18 ms。Locust 本机使用单 FastAPI Worker，10 并发用户轮询四类接口，每轮约 30 秒。

检索与问答对照使用同一份本地历史快照。地点和校名另测 27 道新问法，严格通过由 11/27 提升至 27/27。开放问答质量仍待更广泛的人工复核。 [后端测试](backend/tests) · [Locust 压测脚本](loadtests/locustfile.py)

<details>
<summary>本地构建与数据依赖</summary>

前端需要 Node.js 22.12+。在 `frontend/` 运行 `npm ci` 和 `npm run build`。

后端使用 Python 3.12 与 Docker Compose。完整的历史查询和问答需要自行准备有权使用的数据、检索索引、本地模型权重及 LLM 配置。地图可使用放在 `frontend/src/data/china-map.json` 的授权 GeoJSON。

[Compose 服务](compose.yaml) · [环境变量模板](.env.example)

</details>
