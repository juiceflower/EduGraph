# EduGraph 架构与技术设计

[返回项目首页](../README.md) · [完整评测记录](EVALUATION.md)

EduGraph 把高校检索、专业开设、历史录取和一分一段表接到同一套实体与证据模型。它需要处理两种典型任务。一类是带明确条件的查询，例如某高校在指定省份、年份和批次的专业录取记录。另一类需要读文本，例如学校办学特色、曾用名和本校专业培养说明。两类任务共享实体定位和引用展示，执行时按问题选择查询路径。

## 系统分层

```mermaid
flowchart LR
    UI["Vue 3 · TypeScript · ECharts"] --> API["FastAPI · REST / SSE"]
    API --> Cat["目录与录取服务"]
    API --> QA["Adaptive GraphRAG"]
    API --> Biz["认证、收藏、搜索历史"]
    Cat --> R["Redis · 缓存、会话、限流"]
    Cat --> N["Neo4j · 实体、录取、证据索引"]
    QA --> N
    QA --> R
    QA --> BGE["本地 BGE · Embedding / Reranker"]
    QA --> LLM["可配置云端生成模型"]
    Biz --> M["MySQL · 用户业务数据"]
    Biz --> R
```

| 层 | 职责 |
| --- | --- |
| 前端 | Vue Router 组织高校、专业、录取和问答页面。Pinia 管理会话与问答状态，ECharts 展示关系子图、历史趋势和分数分布。问答中的结构化记录能跳转到筛选条件已填好的数据页。 |
| API | FastAPI 与 Pydantic 校验请求，目录、分数、账号和问答按路由分组。REST 和 SSE 复用用户校验、请求标识与问答服务。 |
| 服务与访问层 | 目录服务负责缓存和回源策略，Repository 负责参数化查询和结果映射。问答服务负责意图识别、检索编排、答案构建与证据契约。连接由应用生命周期管理。 |
| 存储与模型 | Neo4j 保存实体、关系、录取记录和检索索引。MySQL 保存用户、收藏和搜索历史。Redis 保存短期会话实体、登录会话、限流状态和缓存。本地 BGE 执行向量生成与重排，文本问题可由已配置模型选择相关原文。 |

[API 应用入口](../backend/app/main.py) · [生命周期与资源](../backend/app/db/resources.py) · [前端路由](../frontend/src/router.ts) · [Compose 服务](../compose.yaml)

## 图谱模型与数据管道

| 实体或记录 | 建模选择 | 支持的查询 |
| --- | --- | --- |
| `University`、地区、学科 | 高校、地区和学科具有各自身份。高校连接地点、学科和开设实例。 | 地区筛选、关系探索、跨校学科交集。 |
| `MajorConcept` 与 `MajorOffering` | 专业概念用于跨校聚合，开设实例归属于具体高校。专业说明与录取记录按开设实例查证。 | 对比哪些学校开设同一专业，查某校该专业的培养资料与录取记录。 |
| `ScoreRecord` 与 `MajorScoreRecord` | 高校级和专业级录取分开存储。记录保留生源省份、年份、考生类别、批次等口径，并保存来源标识和原始分数值。 | 联合筛选、录取记录查询、历史分数与位次核对。 |
| `FractionalTable` | 按来源稳定标识保存原表、地区、年份、类别、层次和分段明细。查询只解析选中的表，支持整数、小数和明确分段区间。 | 按实际覆盖选条件，查看本段人数、累计人数和原始位次区间。 |
| `Evidence31` | 同一证据上保存文本、768 维向量、实体、来源字段和数据版本。Neo4j 分别维护全文、向量与实体查找索引。 | 关键词召回、语义召回、实体限定检索和逐条引用。 |

迁移后的本地历史快照含 **1,425,250 个节点、2,781,178 条关系**。其中有 2,889 所高校、3,217 个专业概念、26,014 条开设实例、657,834 条高校录取、666,710 条专业录取、449 张一分一段表及 221,243 个分段。各类资料覆盖的年份和院校范围独立。67,267 条检索证据是单独统计的索引语料规模。

迁移先提取只读快照，再规范化、生成稳定标识并导入。完全相同的原始 JSON 去重，条件相同但内容不同的录取记录分别保留。录取分数和位次独立解析，缺失字段保留为空。导入验证文件哈希，以 200 条为一笔事务执行 `MERGE`，事务成功后再更新检查点。该迁移完整重放时新增节点与关系均为 **0**。

[录取导入脚本](../scripts/import_admissions.py) · [一分一段解析](../backend/app/data/fractional.py) · [数据访问](../backend/app/repositories/exploration.py) · [图谱索引定义](../backend/app/db/graph_schema.py)

## 路由与图查询

### 实体定位

请求可携带详情页的公开实体标识，或最多四轮用于指代改写的近期上下文。路由优先保护完整校名，再展开维护过的简称。涉及「交大」等多义简称时，先按省市筛候选，仍有歧义则返回选项和追问。曾用名路径先查校史中的旧名称，再校验更名、前身、合并或源流语境和现校实体，地点另查现校目录。这样答案可以分别标出校史文档和地点记录的实际归属。

### 查询计划

`RetrievalPlan` 记录意图、目标实体、过滤条件、证据通道、检索范围、融合参数、图扩展、重排和证据预算。默认候选数为 20、RRF 参数为 60，证据预算随问题在 5 到 8 条之间调整。明确事实、校史、校内培养、录取和开放描述走各自的取证路径。结构化结果用字段模板呈现，开放文本问题通过原文片段作答。

### 受控图查询

联合选校、专业交集和录取分段查询先转成受约束的 `GraphQueryIR`，按操作枚举选择预定义的参数化 Cypher。选择学校时可同时匹配学校所在地、学科、开设专业和录取条件。录取路径单独解析考生生源地，避免「湖南工业大学」这样的校名地名覆盖题目明确指定的江西生源。联查一分一段表前验证年份、地区、科类与层次，缺条件时追问，缺同口径表时给出缺表提示。

专业分约束绑定到同一开设实例，并保留可识别的批次、招生类型和分数阈值。跨校集合运算要求所有比较对象都读到记录。筛选结果保存所用高校、开设实例和历史录取记录的标识。历史位次联查分两步执行，第一步核对精确分段，第二步依据累计位次查同生源省份、同年、同科类且批次可确认同层次的录取记录。第二步超时时，已核对的位次仍可返回。遇到有歧义的省份组合或当前不能执行的排除条件，会请用户补充或修改条件。

学校与专业复合问题按两条证据槽取证。第一条取校情，第二条沿 `University → OFFERS → MajorOffering` 校验该校开设实例，再读对应培养说明。可从索引取回专业原文，也可从图谱中带来源的后续导入记录取回。若该校缺少原文，已经查到的校情仍可单独展示。

[简称映射](../backend/app/rag/aliases.py) · [校史路由与证据](../backend/app/rag/school_location.py) · [检索计划](../backend/app/rag/plan.py) · [GraphQueryIR](../backend/app/rag/graph_ir.py) · [校内资料检索](../backend/app/rag/school_program.py)

## 混合检索、图扩展与来源核对

| 环节 | 实现 |
| --- | --- |
| 独立召回与降级 | Neo4j 全文和 BGE 向量路径并行。全文漏掉已定位实体时，在该实体的片段内做关键词补查。向量在最多 256 个片段的实体范围内做精确相似度排序，超出后查询全局 ANN，并保留实体、字段、版本与适用过滤条件。各路径区分成功、空结果、超时、故障和熔断。 |
| 超时与恢复 | 全文、向量、Reranker 的默认截止时间分别为 5、8、3 秒。通道连续故障三次会熔断 20 秒，随后允许一次半开探测。向量路径超时后可以返回全文结果，运行中的模型线程在结束前持续持有推理槽。Reranker 故障时使用 RRF 排序。Neo4j 整体不可用时，共用该库的文本索引与图关系一起受影响。 |
| 融合 | 按名次计算 `sum(w / (60 + rank))`。对明确实体的校史、确切词项等查询，关键词和向量基准权重是 0.65 与 0.35，开放描述是 0.40 与 0.60，其余默认等权。只归一化有候选的通道。同一片段在一个通道只投一次票。这里的权重是可回放的策略参数，轨迹包含实际权重和候选名次。 |
| 多跳覆盖 | 查询按实体和维度检查证据槽。最多并行补查两个缺失槽，另可从有界 PPR 邻居取一条相关资料。超过预算的子查询记录跳过原因。曾用名反查先核对完整旧名及叙述关系，再查现校记录。缺一跳时，输出已验证部分或请用户限定对象。 |
| 答案发布 | 记录类答案按字段和图关系渲染。开放问答将有界原文片段交给模型，模型只返回候选编号。应用验证编号和原文字符区间，并从证据重建正文。模型不可用时可呈现本地规则找到的原文。`source_record_id`、`field_path`、`data_version` 和原文区间决定引用指向的历史记录。 |

原文核验保证展示片段能回到文档。目录快照的时效、资料本身的权威性以及检索对问题的覆盖仍需单独评估。带明确来源网页的资料可打开原网页核对。派生专业概念和计算出的图关系在来源面板标注类型及底层记录。

[文本检索](../backend/app/rag/text_search.py) · [容错与融合](../backend/app/rag/retrieval.py) · [原文核验](../backend/app/rag/source_spans.py) · [语料清单](../data/manifests/phase31-corpus.json) · [模型版本](../data/manifests/phase3-models.json)

## REST、SSE 与前端交互

| 请求或事件 | 前端可见行为 |
| --- | --- |
| `POST /api/v1/rag/query` | 返回一次完整 JSON，包括答案、引用、证据和检索轨迹。 |
| `POST /api/v1/rag/query/stream` | 先推送路由、查证进度和证据子图，再发布和 JSON 路径相同的核验结果。 |
| 最终结果 `done` | 点击正文编号定位原文片段和来源字段。子图标出与引用相关的节点，可继续打开高校或分数详情。 |
| `DELETE /api/v1/rag/conversations/{id}/memory` | 清除当前账号下该对话的实体记忆。已开始的同一对话请求无法把已清除的记忆写回来。 |
| 超时、服务不可用或输出守卫触发 | 保留清晰的失败状态和请求标识，前端可让用户手动重试。 |

录取页按上一级真实覆盖加载后续筛选选项。一分一段页通过表标识恢复口径，可直接展开原始记录。录取趋势只在同一招生类型、条件一致、同年记录唯一且分页完整时绘制，否则显示表格。

问答正文保存在前端内存。短期会话记忆按认证账号和会话 UUID 隔离，默认保留两小时。Redis 保存上一轮得到支持的实体 ID、名称、类型及数据版本。追问从已确认实体改写，新问题重新查询知识库。多个候选对应一个指代时请用户确认。浏览器仅保存会话 UUID，刷新后可用来继续追问，用户可关闭记忆读写或清空对话。

[问答 API](../backend/app/api/rag.py) · [前端流处理](../frontend/src/stores/chat.ts) · [引用组件](../frontend/src/components/RagAnswerView.vue) · [历史录取页](../frontend/src/views/ScoresView.vue) · [一分一段页](../frontend/src/views/FractionalView.vue)

## Redis、认证与可观测性

- **公共 Cache Aside。** 用数据版本、业务范围和规范化查询参数构造缓存 Key。对确定不存在的公开实体使用短 TTL 负缓存，异常与超时单独返回。普通缓存 TTL 加随机抖动，降低集中到期的概率。
- **热点重建。** 使用带租约的 Redis 互斥锁。持有者加锁后再读一次缓存，回填与释放都通过 Lua 校验持有者。竞争请求有界退避等待。缓存操作异常时，低成本公共请求可以在有并发上限的回源通道内继续执行。
- **问答两级缓存。** 查询向量按问题、可信用户作用域、模型版本和预处理版本缓存。检索结果再纳入完整计划、数据、索引和语料版本。默认 TTL 分别为 3,600 秒和 600 秒。仅健康且有证据的检索结果回填，故障期间的降级结果不延续到通道恢复后。最终答案按请求构造。
- **认证与限流。** MySQL 保存密码哈希。认证使用 Redis 会话和 HttpOnly Cookie，登出时失效。请求经过 Origin 约束和按账号或可信连接身份计算的滑动窗口限流。Redis 限流用服务端时间和 Lua 维护排序集合，拒绝时返回 429 与 Retry-After。认证或高成本接口的限流依赖故障时返回服务不可用。
- **观测。** 请求标识贯穿 API 与日志。计数区分首次命中、锁等待后命中、逻辑回源、实际 Cypher、重建和降级，便于把缓存效果和数据库工作量放到同一个实验解释。指标按进程采集。

[Cache Aside](../backend/app/services/cache.py) · [认证服务](../backend/app/services/auth.py) · [限流](../backend/app/services/limiter.py) · [运行指标](../backend/app/api/operations.py) · [压测结果与边界](EVALUATION.md#redis-与接口性能)

## 从学习目标反查开设记录

这条路径将用户提供的课程、技能或岗位描述当作检索目标。识别到的高校、省份、层次及标签先进入硬过滤。存在无法核对的高校或不明确的地域限定时，请用户确认条件。查询可按课程和就业场景组织证据。明确提出多个条件时，每个条件均需在同一父文档找到支持，检索用原文相邻片段补足子查询遗漏的材料。

索引从规范化目录和 `OFFERS` 关系一次性构建，发布时原子替换。独立的 SQLite 文件由进程以只读方式访问，快照修订参加缓存键。索引将检索用标题上下文和引用用原文分别保存。每段证据保存文档标识、字符区间、专业开设和来源记录。36,867 个片段关联 26,014 条专业开设关系。按内文归并后发现，**10,903 条培养说明和 19,962 条就业说明跨校复用**。正文将其标注为通用资料，院校归属来自各自的开设记录。

Qwen3-Reranker-0.6B 对通过范围与证据条件筛选的候选重排。默认在本地权重齐备且未显式使用 CPU 时后台预热。加载期间、调用超时或权重缺失时，先返回关键词候选。预热结束后的请求可以使用重排，预热期间的候选排序不会占用后续重排缓存。重排只改变顺序，答案由来源片段和开设记录组装。现有结构化录取、分段、校史等专用路径继续处理各自的数据。 [检索索引](../backend/app/rag/catalog_index.py) · [证据路径](../backend/app/rag/catalog_discovery.py) · [构建脚本](../scripts/build_content_index.py) · [Qwen 权重清单](../data/manifests/catalog-v8-ranker.json)

## Agentic GraphRAG 3.0 升级（混合泛化 · 自主编排 · 声明核验 · 双层记忆）

在保留既有确定性快路径、参数化 Cypher 白名单与录取概率拒答红线的前提下，系统进一步引入四项 2026 工业级能力，应对跨词泛化（OOD）、跨领域多跳复合问题、综合归纳防幻觉以及跨会话个性化记忆需求：

| 模块 | 实现机制 | 核心文件 |
| --- | --- | --- |
| 混合目录专业发现 | 在 `catalog-v8.sqlite3`（36,867 条上下文片段）基础上同步构建同版本 **BGE-base-zh-v1.5 768 维 FP16 稠密向量索引**（`catalog-v8-vectors.npz`），检索前先按 `CatalogScope` 硬过滤合法片段再做向量相似度 + FTS5 词法并行召回（独立熔断）与加权 RRF，随后由本地 `Qwen3-Reranker-0.6B` 精排。版本不一致时自动停用向量层。 | [向量构建](../scripts/build_catalog_vectors.py) · [向量检索](../backend/app/rag/catalog_vectors.py) · [混合发现](../backend/app/rag/catalog_discovery.py) |
| L0/L1/L2 分层上下文与 6 工具 Agent | 参考 ByteDance OpenViking 按需分层加载思路，`load_tiered_context` 提供 **L0 身份卡片 / L1 聚合画像 / L2 可溯源原文** 三级视图。编排器 `AgenticGraphRAG` 通过 OpenAI Function-Calling / MCP 风格的 6 个 Pydantic 强类型只读工具（`resolve_entities`、`graph_filter_schools`、`compare_schools_graph`、`lookup_admissions_and_rank`、`discover_programs_by_goal`、`search_school_evidence`）执行有界循环（`max_steps=3`、`max_tool_calls=6`），同轮多工具并行执行并通过 SSE `agent_step` 实时推送调用轨迹。 | [分层上下文](../backend/app/rag/context_tiers.py) · [工具集](../backend/app/rag/tools.py) · [Agent 编排](../backend/app/rag/agent.py) |
| 声明级核验与自修正漏斗 | 除原有的纯原文摘录模式（`extractive`）外，支持在 `agentic` / `synthesis` 模式下执行三段式闭环：① 强绑定 `[E1]..[Ek]` 编号做自然语言归纳生成；② 将回答拆分为原子陈述句，用 **确定性数值/实体一致性守卫 + 本地 Qwen3-Reranker-0.6B 零成本 NLI 语义蕴含打分** 逐句核验；③ 若发现未证实陈述则触发最多 1 次有界自修正，修正失败时安全降级回原文 `source_spans`。 | [声明核验器](../backend/app/rag/verifier.py) · [本地 NLI 打分](../backend/app/rag/catalog_ranker.py) |
| 工业级双层记忆（Dual-Layer Memory） | **热路径（Hot Path）**沿用 Redis `ConversationMemory`（Lua 墓碑防竞态，保存短期对话指代实体）；**冷路径（Cold Path）**新增 MySQL `user_memory_fact` 持久化表（Alembic 迁移管理），仅从明确的第一人称自我陈述中提取生源地、科类、参考分数、偏好地区/层次、兴趣与排除条件，拒绝误写普通客观查询；同类偏好变更（如模考分数 `615 → 640`）采用 **双时态软失效（`superseded` + `superseded_by_id`）** 保留演进历史，并提供透明的 `GET/DELETE /api/v1/rag/memory` 与前端可视化删除入口。 | [双层记忆](../backend/app/rag/memory.py) · [数据模型](../backend/app/models/business.py) · [数据库迁移](../backend/migrations/versions/c2a9f7d13b08_add_user_memory_fact.py) |

## 工业界实现参考

- **Azure AI Search / Foundry IQ**：混合检索在候选名次上加权、重排在融合之后，复杂问题拆分为有预算的可追踪子查询。 [混合排序](https://learn.microsoft.com/en-us/azure/search/hybrid-search-ranking) · [Foundry IQ 检索规划](https://learn.microsoft.com/en-us/azure/search/agentic-retrieval-overview)
- **Anthropic Contextual Retrieval & Agentic Search**：上下文标题联合向量编码、强类型工具调用与单轮并行多工具取证。
- **ByteDance OpenViking / Tencent WeKnora / Google Grounding / Mem0 & Zep**：L0/L1/L2 渐进式上下文披露、混合检索 + ReAct 工具编排、独立声明级蕴含核验漏斗与双时态冲突记忆治理。
- Azure 的熔断模式使用短暂隔离和半开探测应对依赖故障。EduGraph 为全文、向量、重排及图查询等路径记录故障和恢复状态。 [Azure Architecture Center](https://learn.microsoft.com/en-us/azure/architecture/patterns/circuit-breaker)
- Google Cloud Agent Search 将具体声明关联到支持它的资料片段。EduGraph 对开放问答发布可回查的原文区间，对数字和集合关系采用可重放的记录查询。 [Google Cloud Check Grounding](https://docs.cloud.google.com/generative-ai-app-builder/docs/check-grounding)
- Amazon Bedrock AgentCore 按用户和会话组织短期记忆，并按策略处理长期记录。EduGraph 保存会话级实体锚点，覆盖当前产品的多轮指代需求。 [AgentCore Memory](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/memory-organization.html)
- Anthropic 的 Contextual Retrieval 在入索引前为片段补充其文档语境，Google Cloud 将语义重排作为独立阶段。EduGraph 从已审核的目录字段构造检索上下文，保留独立原文，并用阿里 Qwen3 在同一候选池上验证重排收益。 [Anthropic Contextual Retrieval](https://www.anthropic.com/research/contextual-retrieval) · [Google Cloud Ranking](https://docs.cloud.google.com/generative-ai-app-builder/docs/ranking) · [Qwen3 Embedding and Reranking](https://qwenlm.github.io/blog/qwen3-embedding/)
