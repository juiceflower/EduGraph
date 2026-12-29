<p align="center">
  <img src="docs/evidence/portfolio/cover.webp" alt="EduGraph" width="100%">
</p>

<p align="center"><strong>高校知识图谱与可溯源问答</strong></p>
<p align="center">从高校和专业检索，到历史录取与位次核对，每一步都能回到来源记录。</p>

<p align="center">
  <strong>2,889</strong> 所高校&emsp;·&emsp;
  <strong>26,014</strong> 条专业开设实例<br>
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

> **「我想学无人机飞行控制，广东有哪些高职专业有相关培养内容？」**
>
> 系统先检索课程与培养原文，再核对专业和学校的开设关系，最终只展示符合地区、层次及内容条件的资料。不同院校目录复用同一段文字时，回答标注为通用专业资料，并提供实际开设记录入口。

> **「华南工学院现在叫什么，在哪座城市？」**
>
> 校史片段将曾用名关联到华南理工大学，现校目录记录则支持「广州」。答案附两条引用，可以分别核对校史和地点。

- **简称消歧。** 问「交大在哪」时，系统会列出候选。补充「西安」后，才按西安交通大学的目录核对地点。
- **历史位次核对。** 查询天津中医药大学中医学 2021 年在天津的本科批 A 段录取时，可从 **643 分**的录取记录跳到同科类、同层次的一分一段原表，核对累计位次 **5,330**。

## 检索架构

```mermaid
flowchart TD
    Q["用户问题"] --> R["意图识别与实体定位"]
    R -->|"选校、录取、位次"| C["参数化 Cypher 与同口径表查询"]
    R -->|"校史、地点、校内培养"| E["校史原文 · 实体归属 · 目录字段"]
    R -->|"课程、技能、岗位找专业"| P["上下文化专业索引 · 同文档证据拼接 · 本地 Qwen3 重排"]
    R -->|"开放问答"| H["并行全文与向量 · 按名次融合"]
    C --> A["带来源的结构化回答"]
    E --> A
    H --> G["补齐证据槽 · 按原文区间发布"]
    A --> U["SSE 问答 · 来源记录与子图"]
    G --> U
    P --> U
```

### 查询计划与数据语义

**实体定位 → 检索计划 → 取证 → 回答与引用**。查询先确认学校、专业和录取口径，再由 `RetrievalPlan` 选择结构化、图查询、全文或向量等通道。联合选校、跨校交集和一分一段查询经 `GraphQueryIR` 落到预定义的参数化 Cypher，查不到同年、同生源、同科类、同层次的原表时明确提示。 [检索计划](backend/app/rag/plan.py) · [图查询](backend/app/rag/graph_ir.py)

专业概念用于跨校比较，开设实例保存具体高校与该专业的关系。录取分数和培养说明均按实例查证。校史反查先找可信的更名、前身或合并语境，再补现校的地点记录，原文和地点保留各自的来源。 [校史检索](backend/app/rag/school_location.py) · [校内培养取证](backend/app/rag/school_program.py)

### 多路降级与按原文答复

全文与 BGE 向量并行执行，每路有独立超时和熔断。某一路失败后仍使用健康通道的候选，重排失败时使用 RRF 排序。确切词项和已定位高校的校史侧重关键词，开放描述侧重向量。融合轨迹可查看实际权重、候选名次和故障状态。多维问题按学校与维度检查证据覆盖，局部图扩展最多两跳，位次联查中断时仍能返回已核对的分段。 [文本检索](backend/app/rag/text_search.py) · [容错与融合](backend/app/rag/retrieval.py)

历史分数、集合交集和位置沿用结构化记录。开放问答由模型选择候选原文编号，应用按原始证据中的字符区间还原引用。JSON 和 SSE 共用答案发布逻辑。前端先显示检索进度，核验后显示回答，点击引用可核对原文、来源记录、数据版本和相关图谱。 [原文核验](backend/app/rag/source_spans.py) · [问答 API](backend/app/api/rag.py) · [引用展示](frontend/src/components/RagAnswerView.vue)

会话记忆默认保留两小时，按账号与对话隔离。追问只从已经核对的实体解析指代，用户可关闭记忆或清空当前对话。 [会话记忆](backend/app/rag/memory.py) · [工业界实现参考](docs/ARCHITECTURE.md#工业界实现参考)

### 按内容找专业

独立的 SQLite FTS5 索引覆盖 26,014 条已校验的专业开设关系，含 36,867 段专业培养与就业原文。检索将文档标题、字段和已确认的院校范围用于召回。需要多个证据时在同一原文中查找完整的匹配片段，再串起原文、开设实例与高校。Qwen3 对候选进行本地重排，权重尚未准备时使用关键词排名。 [索引构建](scripts/build_content_index.py) · [检索与开设组装](backend/app/rag/catalog_discovery.py) · [模型清单](data/manifests/catalog-v8-ranker.json)

### 存储、导入和服务治理

本地历史快照含 **142 万余节点、278 万余关系**，其中包括 **65.8 万条高校录取**和 **66.7 万条专业录取**。Neo4j 保存图谱与索引，MySQL 保存账号、收藏和搜索历史。导入按来源生成稳定 ID，分批事务提交并保存检查点，完整录取重放新增节点和关系均为零。Redis 分别提供公共 Cache Aside、按用户作用域隔离的问答缓存、会话和滑动窗口限流。热点回填使用带租约的锁，Lua 校验持有者，公共回源设并发上限。 [录取导入](scripts/import_admissions.py) · [缓存与回源](backend/app/services/cache.py) · [完整架构与技术设计](docs/ARCHITECTURE.md)

## 实测结果

按内容反查专业的另一批冻结题中，前 3 条专业命中从 V7 的 **1/12** 提升到关键词版的 **9/12**、Qwen3 版的 **10/12**。三组均通过这批题中的 3 道拒答题。 [按内容找专业 A/B](docs/EVALUATION.md#按内容找专业-ab)

可靠性升级新增冻结题集和重放脚本。用源记录及原文片段分别核对证据召回与发布答案，覆盖新组合、多跳断链、出处不符和应拒答场景。 [可靠性验收结果与命令](docs/EVALUATION.md#可靠性验收) · [题集](eval/reliability/benchmark.json)

### 评测迭代

| 阶段 | 当时的问题与改动 | 实验结果 |
| --- | --- | --- |
| **V1 · 四组基线** | 对比 LLM Only、Vector、固定 Hybrid 与 Adaptive。初版 Adaptive 暴露省份和批次解析问题。 | 原 40 道测试题回归，路由 **33/40 → 40/40**，数值目标 **0/7 → 7/7**。 |
| **V2 · 评分审计与留出集** | 比较题按校拆分，闭合题同时检查主体、条件、数值与引文。用 67,267 条统一语料复测。 | 100 题留出集上，固定 Hybrid 与 Adaptive 的多事实覆盖为 **88.70% / 88.89%**，重排 **100 / 2** 次，Cypher **700 / 427** 次。 |
| **受控图查询 · v3 对照** | 加入联合选校、专业交集、同口径分数和分段联动。PPR 消融定位到复合题路由缺口。 | 120 道冻结题中 116 道可比，Vector、固定 Hybrid、Adaptive 严格通过为 **12、12、72 题**。 |
| **v3 回归 · 证据归属** | 先修复学校简介与本校培养的双路证据，再补校址、曾用名和简称消歧。 | 同一批可比题 **72/116 → 85/116 → 116/116**。新增校内复合问法 **20/20**，新增地点与校名问法 **27/27**。 |
| **真实 SSE 复测** | 从录取口径修订继续验证真实回答，另做同模型、同提示的受控生成。 | 新冻结 12 题，关键内容与必要引用 **3/12 → 11/12**，云调用 **7 → 2**。固定生成 6 题 **0/6 → 5/6**。 |

阶段分数分别来自原题回归、未参与调参的留出题、离线检索或真实问答。116/116 是对已知失败修复后的检索回归。真实问答复测仍有一道「先问课程、再问校情」的题因专业名抽取错误而漏引培养资料。 [评测方法、每轮对照及消融结果](docs/EVALUATION.md)

### 接口与缓存压测

10 并发用户通过 Locust 轮询高校详情、专业详情、图谱邻居和分数查询，单 FastAPI Worker，每轮约 30 秒。Redis 预热后，两轮 P95 分别由 **46.59 → 25.91 ms** 和 **42.72 → 25.18 ms**，实际 Cypher 从 **6,537 / 6,656** 降至 **0 / 0**。热点重建对照中，两组各 200 请求，加锁后实际回源从 **17 次降至 10 次**。 [完整性能口径](docs/EVALUATION.md#redis-与接口性能) · [Locust 脚本](loadtests/locustfile.py)

<details>
<summary>本地构建与数据依赖</summary>

前端需要 Node.js 22.12+。在 `frontend/` 运行 `npm ci` 和 `npm run build`。

后端使用 Python 3.12 与 Docker Compose。完整的历史查询和问答需要自行准备有权使用的数据、检索索引、本地模型权重及 LLM 配置。地图可使用放在 `frontend/src/data/china-map.json` 的授权 GeoJSON。

[Compose 服务](compose.yaml) · [环境变量模板](.env.example)

</details>
