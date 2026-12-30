<p align="center">
  <img src="docs/evidence/portfolio/cover.webp" alt="EduGraph" width="100%">
</p>

<p align="center"><strong>高校知识图谱与 Agentic GraphRAG</strong></p>
<p align="center">查高校、专业和历史录取，把多步推理结果追溯到原始记录。</p>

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
  <a href="docs/evidence/portfolio/home.webp"><img src="docs/evidence/portfolio/home.webp" alt="项目首页，包含高校与专业搜索入口" width="48%"></a>
  &nbsp;
  <a href="docs/evidence/portfolio/rag-evidence.webp"><img src="docs/evidence/portfolio/rag-evidence.webp" alt="Agentic 跨校问答的六次只读工具调用轨迹与编号引用" width="48%"></a>
  <br><sub>项目首页&emsp;·&emsp;Agentic 问答与取证轨迹</sub>
</p>

<p align="center">
  <a href="docs/evidence/portfolio/universities.webp"><img src="docs/evidence/portfolio/universities.webp" alt="高校目录，支持按名称、地区与属性筛选" width="48%"></a>
  &nbsp;
  <a href="docs/evidence/portfolio/graph.webp"><img src="docs/evidence/portfolio/graph.webp" alt="以北京大学为中心的高校与学科知识图谱" width="48%"></a>
  <br><sub>高校检索&emsp;·&emsp;知识图谱探索</sub>
</p>

<p align="center">
  <a href="docs/evidence/portfolio/score-distribution.webp"><img src="docs/evidence/portfolio/score-distribution.webp" alt="一分一段记录及分数分布柱状图" width="48%"></a>
  &nbsp;
  <a href="docs/evidence/portfolio/memory.webp"><img src="docs/evidence/portfolio/memory.webp" alt="长期偏好记忆，展示演示账号中 615 分被 640 分替代的历史记录" width="48%"></a>
  <br><sub>一分一段分布&emsp;·&emsp;长期记忆与更替历史</sub>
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
    Q["问题 · 回答模式 · 可选记忆"] --> R["意图识别与实体定位"]
    R -->|"录取、位次、实体事实"| C["参数化 Cypher 与同口径查询"]
    R -->|"原文、课程、岗位找专业"| H["全文 + BGE 向量 · 按实体或目录范围取证"]
    R -->|"跨域复合问题"| P["Agentic 规划 · 并行调用只读工具"]
    P --> E["L0 实体卡片 → L1 聚合画像 → L2 可溯源原文"]
    H --> G["原文摘录或带引用归纳"]
    E --> V["声明级核验 · 最多一次修正"]
    V -->|"证据不足"| G
    V --> U["SSE · 工具轨迹、引用与子图"]
    C --> U
    G --> U
```

### Agentic GraphRAG 3.0

常规事实、分数与位次走确定性查询。跨领域复合问题可进入有预算的工具循环，默认最多 **3 步、6 次工具调用**。六个强类型只读工具负责实体解析、选校筛选、跨校比较、历史录取与位次联查、按目标找专业和校内证据查询。同一轮可并行取证，SSE 的 `agent_step` 事件会显示实际工具调用。上下文按 L0 实体卡片、L1 聚合画像、L2 原文逐级加载。 [编排器](backend/app/rag/agent.py) · [只读工具](backend/app/rag/tools.py) · [分层上下文](backend/app/rag/context_tiers.py)

对需要归纳的答复，系统把回答拆成声明，用确定性数字与实体检查，以及本地 Qwen3 的语义蕴含打分核对引用。证据不足时最多修正一次，仍无法支持时回退到可回查的原文区间或结构化记录。问答工作台可切换自动、Agentic 多步、归纳核验和仅原文摘录。 [声明核验](backend/app/rag/verifier.py) · [回答模式与 SSE](backend/app/api/rag.py)

### 查询计划与数据语义

**实体定位 → 检索计划 → 取证 → 回答与引用**。查询先确认学校、专业和录取口径，再由 `RetrievalPlan` 选择结构化、图查询、全文或向量等通道。联合选校、跨校交集和一分一段查询经 `GraphQueryIR` 落到预定义的参数化 Cypher，查不到同年、同生源、同科类、同层次的原表时明确提示。 [检索计划](backend/app/rag/plan.py) · [图查询](backend/app/rag/graph_ir.py)

专业概念用于跨校比较，开设实例保存具体高校与该专业的关系。录取分数和培养说明均按实例查证。校史反查先找可信的更名、前身或合并语境，再补现校的地点记录，原文和地点保留各自的来源。 [校史检索](backend/app/rag/school_location.py) · [校内培养取证](backend/app/rag/school_program.py)

### 多路降级与按原文答复

全文与 BGE 向量并行执行，每路有独立超时和熔断。某一路失败后仍使用健康通道的候选，重排失败时使用 RRF 排序。确切词项和已定位高校的校史侧重关键词，开放描述侧重向量。融合轨迹可查看实际权重、候选名次和故障状态。多维问题按学校与维度检查证据覆盖，局部图扩展最多两跳，位次联查中断时仍能返回已核对的分段。 [文本检索](backend/app/rag/text_search.py) · [容错与融合](backend/app/rag/retrieval.py)

历史分数、集合交集和位置沿用结构化记录。开放问答由模型选择候选原文编号，应用按原始证据中的字符区间还原引用。JSON 和 SSE 共用答案发布逻辑。前端先显示检索进度，核验后显示回答，点击引用可核对原文、来源记录、数据版本和相关图谱。 [原文核验](backend/app/rag/source_spans.py) · [问答 API](backend/app/api/rag.py) · [引用展示](frontend/src/components/RagAnswerView.vue)

### 双层记忆与用户控制

- **短期会话记忆。** Redis 按账号与对话保存已经核对的实体，默认保留两小时，用于解析「该校」「这个专业」等追问。用户可以关闭双层记忆，或清空当前会话的实体焦点。
- **长期考情与偏好。** MySQL 的 `user_memory_fact` 只接收明确的第一人称陈述，例如生源地、科类、参考分数和专业兴趣。新分数从 615 更新到 640 时，旧值保留为「已更替」，后续查询读取当前值。用户可以查看当前与历史偏好，单条删除或清空。宫格里的考情是一组演示问句。 [记忆实现](backend/app/rag/memory.py) · [数据库迁移](backend/migrations/versions/c2a9f7d13b08_add_user_memory_fact.py)

### 按内容找专业

独立目录索引覆盖 **26,014 条专业开设关系、36,867 段培养与就业资料**。新版将 SQLite FTS5 与同版本的 **BGE 768 维向量**并行召回，在向量排序前按学校、省份、培养层次等条件限定候选。通过加权 RRF 合并名次，再用本地 Qwen3 重排。结果把匹配原文、具体开设实例和高校连在一起。向量版本不一致时停用该通道。 [全文索引构建](scripts/build_content_index.py) · [向量索引构建](scripts/build_catalog_vectors.py) · [混合检索](backend/app/rag/catalog_discovery.py)

### 存储、导入和服务治理

本地历史快照含 **142 万余节点、278 万余关系**，其中包括 **65.8 万条高校录取**和 **66.7 万条专业录取**。Neo4j 保存图谱与索引，MySQL 保存账号、收藏和搜索历史。导入按来源生成稳定 ID，分批事务提交并保存检查点，完整录取重放新增节点和关系均为零。Redis 分别提供公共 Cache Aside、按用户作用域隔离的问答缓存、会话和滑动窗口限流。热点回填使用带租约的锁，Lua 校验持有者，公共回源设并发上限。 [录取导入](scripts/import_admissions.py) · [缓存与回源](backend/app/services/cache.py) · [完整架构与技术设计](docs/ARCHITECTURE.md)

## 实测结果

### 本轮 Agentic GraphRAG 3.0

| 实验 | 结果 | 判定口径 |
| --- | --- | --- |
| **新学习目标找专业** | Top-1 **5/8 → 8/8**，Top-3 **7/8 → 8/8** | 8 道题没有命中维护的同义词，比对 FTS5 与「FTS5 + BGE + Qwen3」整条链路。另有 2 道域外负例，混合方案误召回 **0/2**。 |
| **Agentic 多步与声明核验** | 三个案例的声明通过数为 **9/10、7/8、7/8** | 覆盖曾用名后跨校比较、倒装复合问法、历史位次与按目标找专业的并行工具调用。其中一个案例触发一次自修正。 |
| **长期记忆与用户隔离** | 演示分数 **615 → 640**，旧值可追溯 | 两轮问答验证省份与科类沿用、参考分数更新。后端回归另覆盖不同账号的读取与删除隔离。 |

结果来自这轮小样本、指定本地历史快照和模型配置。Top-1/Top-3 按预设专业名称关键词判定，声明通过数来自本地核验器。截图验收时另有一次跨域问答完成了工具调用，但未返回该案例预期的历史位次。功能发布的全量后端回归为 **200 项通过**。 [完整实验与失败边界](docs/EVALUATION.md#agentic-graphrag-30-首次-ood-评测与端到端实测) · [题集](eval/agentic_v3/ood_questions.json) · [运行脚本](eval/agentic_v3/run_ood_eval.py)

### 此前的对照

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
