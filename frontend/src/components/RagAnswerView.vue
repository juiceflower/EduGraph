<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  answerParts,
  entityPath,
  type Evidence,
  type GraphConditions,
  type GroundingInfo,
  type RagAnswer,
  type SubgraphData,
  type SubgraphNode,
} from '../chat'
import SubgraphView from './SubgraphView.vue'

const props = defineProps<{ result: RagAnswer }>()
const emit = defineEmits<{ followUp: [node: SubgraphNode]; askPrompt: [question: string]; editConditions: [value: GraphConditions] }>()
const selected = ref<Evidence>()
const open = ref(false)
const showSubgraph = ref(true)

const parts = computed(() => answerParts(props.result))
const displayEvidence = computed(() =>
  [...props.result.evidence].sort((a, b) => {
    const rank = (id: string) =>
      props.result.citations.indexOf(id) < 0 ? 999 : props.result.citations.indexOf(id)
    return rank(a.evidence_id) - rank(b.evidence_id)
  }),
)
const degraded = computed(() => props.result.degraded_reasons)
const subgraph = computed(() => props.result.retrieval_trace.subgraph as SubgraphData | undefined)
const rewrittenQuery = computed(() => props.result.retrieval_trace.rewritten_query as string | undefined)
const grounding = computed(() => props.result.retrieval_trace.grounding as GroundingInfo | undefined)
const conditions = computed(() => {
  const filters = props.result.retrieval_trace.filters as { graph_ir?: GraphConditions } | undefined
  return filters?.graph_ir
})
const adjustableConditions = computed(() => ['multi_hop_filter', 'fractional_linkage'].includes(conditions.value?.operation || ''))
const conditionTags = computed(() => {
  const c = conditions.value
  if (!c) return []
  const scores = [c.score_min ?? c.score_exact, c.score_max ?? c.score_exact]
  let score = ''
  if (scores[0] != null && scores[1] != null) score = scores[0] === scores[1] ? `${scores[0]} 分` : `${scores[0]}–${scores[1]} 分`
  else if (scores[0] != null) score = `${scores[0]} 分及以上`
  else if (scores[1] != null) score = `${scores[1]} 分及以下`
  return [
    c.province_name && `学校所在地 · ${c.province_name}`,
    c.city_name && `城市 · ${c.city_name}`,
    c.score_province_name && `生源地 · ${c.score_province_name}`,
    ...(c.honors || []), c.major_name && `专业 · ${c.major_name}`,
    c.discipline_name && `学科 · ${c.discipline_name}`,
    c.year && `${c.year} 年`, c.category, c.degree, c.batch,
    score && `${c.score_scope === 'major' ? '专业最低分' : c.score_scope === 'school' ? '院校最低分' : '分数'} · ${score}`,
  ].filter(Boolean)
})

type MatchedSchool = {
  province_name?: string
  city_name?: string
  honor_tags?: string[]
  matched_offerings?: Array<{ entity_id: string; name: string }>
  historical_score?: {
    scope: 'school' | 'major'; province_id: string; year: number; province_name: string
    category: string; batch: string; enrollment_type?: string; score: number; rank?: number
  }
}
const matchedSchools = computed(() => displayEvidence.value.flatMap(e => {
  if (e.field_path !== 'multi_hop_filter') return []
  try { return [{ evidence: e, match: JSON.parse(e.text) as MatchedSchool }] } catch { return [] }
}))
const fractionalLink = computed(() => {
  const e = props.result.evidence.find(item => item.field_path === 'fractional')
  if (!e) return undefined
  try {
    const item = JSON.parse(e.text)
    return item.table_id ? { path: '/fractional', query: { table_id: item.table_id, score: String(item.query_score) } } : undefined
  } catch { return undefined }
})
const evidenceNodeIds = computed(() => props.result.evidence.flatMap(e => {
  if (!props.result.citations.includes(e.evidence_id)) return []
  const ids = [e.entity_id]
  try {
    const item = JSON.parse(e.text)
    if (item.table_id) ids.push(item.table_id)
    for (const offering of item.matched_offerings || []) ids.push(offering.entity_id)
    const record = item.historical_score?.record_id || item.record_id
    if (record) ids.push(`score-node-${record}`)
  } catch { /* 普通文本以其实体标识关联图谱。 */ }
  return ids
}))

const routeLabelMap: Record<string, string> = {
  graph_reasoning: '多跳图推理',
  fractional_lookup: '一分一段联动',
  comparison: '跨校图+文对比',
  graph_relation: '图谱关系',
  score_lookup: '历史分数',
  entity_lookup: '结构化事实',
  semantic_qa: '语义+子图问答',
}

const kind = computed(() =>
  props.result.usage.generation_fallback
    ? '资料摘录'
    : degraded.value.includes('output_token_budget_reached')
      ? '请缩小问题'
      : degraded.value.includes('invalid_citation')
        ? '引用未核验'
        : props.result.route === 'clarify'
          ? '需要补充信息'
          : props.result.route === 'insufficient_evidence' || !props.result.citations.length
            ? '资料不足'
            : props.result.retrieval_trace.school_program
              ? '学校与本校专业资料'
            : routeLabelMap[props.result.route] || '有据可查',
)

function show(id: string) {
  selected.value = props.result.evidence.find((e) => e.evidence_id === id)
  open.value = !!selected.value
}

function safeUrl(value: string | null) {
  try {
    const url = new URL(value || '')
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url.href : null
  } catch {
    return null
  }
}

const sourceFields = computed(() => {
  try {
    const value = JSON.parse(selected.value?.text || '')
    if (!value || typeof value !== 'object' || Array.isArray(value)) return []
    const labels: Record<string, string> = {
      name: '名称',
      scope: '统计范围',
      total_universities: '高校总数',
      common_discipline_count: '共同学科数',
      common_major_count: '共同专业数',
      province_name: '省份',
      city_name: '城市',
      address: '地址',
      degree: '培养层次',
      duration: '学制',
      year: '年份',
      category: '考生类别',
      batch: '批次',
      enrollment_type: '招生类型',
      score_band: '分数段',
      same_score_count: '同分人数',
      cumulative_rank: '历史累计位次',
      score: '最低分',
      rank: '最低位次',
      low_score_raw: '原始值',
    }
    return Object.entries(labels)
      .filter(([key]) => key in value)
      .map(([key, label]) => ({ label, value: value[key] ?? '未记录' }))
  } catch {
    return []
  }
})

const CHANNEL_LABELS: Record<string, string> = {
  structured: '结构化资料',
  structured_score: '历史高校分',
  graph: '图谱关系',
  multi_hop_filter: '多跳图约束筛选',
  set_compare: '跨校图集合对比',
  graph_set_compare: '跨校图集合对比',
  aggregate_summary: '图谱社区汇总',
  fractional_linkage: '一分一段位次联动',
  major_score_lookup: '专业历史录取',
  ppr_subgraph: '局部 PPR 子图',
  text_to_entity_bridge: '两阶段实体接地',
  fulltext: '全文检索',
  entity_exact_vector: '实体内精确向量',
  global_ann_postfilter: '全局向量检索',
  rerank: '语义重排',
  facet_retrieval: '按缺失维度补查',
  ppr_evidence: '图关联证据召回',
  vector: '语义检索',
  retrieval_cache: '本次检索命中缓存',
}

const channels = computed(() =>
  [
    ...new Set(
      ((props.result.retrieval_trace.channels as string[]) || []).map(
        (c) => CHANNEL_LABELS[c] || c,
      ),
    ),
  ].join(' · '),
)

// 根据当前回答的实体/结果生成一键追问建议，让多轮图谱探索零输入成本。
const followUpSuggestions = computed(() => {
  const schools = props.result.entities.filter((e) => e.type === 'University')
  const matchedSchools = props.result.evidence
    .filter((e) => e.entity_type === 'University')
    .map((e) => e.title)
    .filter((name, i, arr) => name && arr.indexOf(name) === i && !name.includes(' vs '))
  const tips: string[] = []
  if (schools.length === 1) {
    const name = schools[0].name
    if (props.result.route !== 'graph_relation') tips.push(`沿图谱查看${name}关联哪些学科`)
    if (props.result.route !== 'semantic_qa') tips.push(`请根据历史简介简要介绍${name}的办学特色`)
    tips.push(`它和${name === '清华大学' ? '北京大学' : '清华大学'}有哪些共同学科与差异？`)
  } else if (matchedSchools.length >= 2) {
    tips.push(`对比${matchedSchools[0]}和${matchedSchools[1]}的共同学科与差异专业`)
    tips.push(`查看${matchedSchools[0]}的关联学科与办学特色`)
  } else if (matchedSchools.length === 1) {
    tips.push(`沿图谱查看${matchedSchools[0]}关联哪些学科`)
    tips.push(`请根据历史简介介绍${matchedSchools[0]}的办学特色`)
  }
  return tips.slice(0, 3)
})
</script>

<template>
  <div class="rag-answer">
    <div class="answer-heading">
      <span class="assistant-avatar" aria-hidden="true">✧</span>
      <b>EduGraph 知识助手</b>
      <span
        v-if="grounding && grounding.checked_claims > 0"
        class="grounding-pill"
        :class="{ warn: grounding.support_ratio < 0.8 }"
      >
        引用规则检查 {{ grounding.supported_claims }}/{{ grounding.checked_claims }}
      </span>
      <span
        class="answer-kind"
        :class="{ 'is-limited': !result.citations.length || result.usage.generation_fallback }"
      >
        {{ kind }}
      </span>
    </div>

    <p v-if="rewrittenQuery" class="rewrite-pill">
      已结合上文实体改写为：<strong>{{ rewrittenQuery }}</strong>
    </p>

    <div v-if="conditionTags.length || adjustableConditions" class="rag-conditions">
      <strong>本次查询条件</strong>
      <div class="rag-condition-tags"><span v-for="tag in conditionTags" :key="String(tag)">{{ tag }}</span></div>
      <button v-if="adjustableConditions && conditions" type="button" class="text-button" @click="emit('editConditions', conditions)">调整条件</button>
    </div>

    <p v-if="degraded.includes('generation_unavailable_evidence_only')" class="answer-notice">
      生成服务暂不可用，以下仅展示检索原文，没有用猜测补齐综合结论。
    </p>
    <p v-else-if="degraded.includes('output_token_budget_reached')" class="answer-notice">
      本次回答过长，未返回不完整结论。建议一次只问一个方面。
    </p>
    <p v-else-if="degraded.includes('invalid_citation')" class="answer-notice">
      引用未通过核验，已停止展示生成结论。可以查看检索资料或缩小问题范围。
    </p>
    <p v-else-if="degraded.includes('incomplete_entity_coverage')" class="answer-notice">
      部分对象没有足够资料，本次结果可能不完整。
    </p>
    <p v-if="degraded.includes('missing_school_offering_description') && !result.retrieval_trace.school_program" class="answer-notice">
      当前证据缺少该校这一开设专业的培养说明。可在高校详情核对开设记录。
    </p>

    <div class="answer-prose" :class="{ 'school-summary': matchedSchools.length }">
      <template v-for="(part, i) in parts" :key="i">
        <button
          v-if="part.kind === 'citation'"
          class="inline-citation"
          :aria-label="'查看来源' + part.text"
          @click="show(part.id)"
        >
          {{ part.text }}
        </button>
        <strong v-else-if="part.kind === 'bold'">{{ part.text }}</strong>
        <span v-else>{{ part.text }}</span>
      </template>
    </div>

    <div v-if="matchedSchools.length" class="rag-school-results">
      <article v-for="{ evidence, match } in matchedSchools" :key="evidence.evidence_id" class="rag-school-result">
        <RouterLink v-if="entityPath(evidence)" class="rag-school-name" :to="entityPath(evidence)!">{{ evidence.title }} ↗</RouterLink>
        <p>{{ [match.province_name, match.city_name, ...(match.honor_tags || [])].filter(Boolean).join(' · ') }}</p>
        <div v-if="match.matched_offerings?.length" class="rag-result-links">
          <RouterLink v-for="offering in match.matched_offerings" :key="offering.entity_id" :to="`/majors/${offering.entity_id}`">{{ offering.name }} ↗</RouterLink>
        </div>
        <template v-if="match.historical_score">
          <p><strong>{{ match.historical_score.scope === 'major' ? '历史专业最低分' : '历史院校最低分' }} {{ match.historical_score.score }}</strong>
            · {{ match.historical_score.year }} 年 {{ match.historical_score.province_name }}{{ match.historical_score.category }}
            · {{ match.historical_score.batch }}
          </p>
          <RouterLink :to="{ path: '/scores', query: {
            university_id: evidence.entity_id,
            mode: match.historical_score.scope,
            offering_id: match.historical_score.scope === 'major' ? match.matched_offerings?.[0]?.entity_id : undefined,
            province_id: match.historical_score.province_id,
            year: match.historical_score.year, category: match.historical_score.category,
            batch: match.historical_score.batch, enrollment_type: match.historical_score.enrollment_type,
          }}">核对同口径录取记录 ↗</RouterLink>
        </template>
        <button type="button" class="text-button" @click="show(evidence.evidence_id)">查看入选依据</button>
      </article>
    </div>
    <RouterLink v-if="fractionalLink" class="rag-fractional-link" :to="fractionalLink">打开同年份、同科类的一分一段原表 ↗</RouterLink>

    <div v-if="subgraph && subgraph.nodes.length > 0" class="subgraph-wrapper">
      <button type="button" class="subgraph-toggle" @click="showSubgraph = !showSubgraph">
        <span>
          {{ showSubgraph ? '▾' : '▸' }} 查看本次推理子图（{{ subgraph.stats.node_count }} 节点 ·
          {{ subgraph.stats.edge_count }} 关系<template v-if="subgraph.stats.ppr_applied"> · PPR</template>）
        </span>
      </button>
      <SubgraphView v-if="showSubgraph" :subgraph="subgraph" :evidence-node-ids="evidenceNodeIds" :focused-node-id="selected?.entity_id" @follow-up="emit('followUp', $event)" />
    </div>

    <div v-if="result.evidence.length" class="evidence-section">
      <p>{{ result.citations.length ? '引用与相关资料' : '检索到的资料，可自行核对' }}</p>
      <div class="evidence-cards">
        <button
          v-for="e in displayEvidence"
          :key="e.evidence_id"
          class="evidence-card"
          @click="show(e.evidence_id)"
        >
          <span class="evidence-number">
            {{ result.citations.indexOf(e.evidence_id) >= 0 ? result.citations.indexOf(e.evidence_id) + 1 : '·' }}
          </span>
          <span>
            <strong>{{ e.title }}</strong>
            <small>
              {{
                e.source_kind === 'derived_entity'
                  ? '派生专业概念'
                  : e.source_kind === 'graph'
                    ? '图谱推理证据'
                    : e.source_kind === 'structured'
                      ? '结构化记录'
                      : '历史资料'
              }}
              · 查看原文
            </small>
          </span>
          <span aria-hidden="true">↗</span>
        </button>
      </div>
    </div>

    <div v-if="!result.citations.length" class="fallback-links">
      <RouterLink to="/universities">高校目录 ↗</RouterLink>
      <RouterLink to="/majors">专业目录 ↗</RouterLink>
      <RouterLink to="/scores">录取数据 ↗</RouterLink>
      <RouterLink to="/fractional">一分一段 ↗</RouterLink>
    </div>

    <div v-if="result.route === 'clarify' && result.entities.length" class="clarify-entities">
      <span>也可以先确认你要问的对象：</span>
      <template v-for="e in result.entities.slice(0, 6)" :key="e.entity_id">
        <RouterLink v-if="entityPath(e)" :to="entityPath(e)!">{{ e.name }} · 查看详情 ↗</RouterLink>
      </template>
    </div>

    <div v-if="followUpSuggestions.length" class="followup-chips">
      <span>继续追问：</span>
      <button
        v-for="tip in followUpSuggestions"
        :key="tip"
        type="button"
        class="followup-chip"
        @click="emit('askPrompt', tip)"
      >
        {{ tip }} ↗
      </button>
    </div>

    <details class="answer-details">
      <summary>
        本次 GraphRAG 检索说明
        <span v-if="result.timings.total_ms">· {{ (result.timings.total_ms / 1000).toFixed(2) }} 秒</span>
      </summary>
      <p>
        通道：{{ channels || '规则判断，尚未检索' }}；{{ result.evidence.length }} 条资料，{{ result.citations.length }} 条被引用。
      </p>
      <p v-if="grounding && grounding.checked_claims > 0">
        声明级支撑核验：{{ grounding.supported_claims }} / {{ grounding.checked_claims }} 条陈述通过关键词与数值一致性检查。
      </p>
      <p>
        引用可追溯到本次资料，但不等于所有结论已经人工审核。资料为历史快照，不做录取概率预测。
      </p>
    </details>

    <el-drawer v-model="open" title="核对资料来源" size="min(520px, 94vw)">
      <template v-if="selected">
        <p class="eyebrow">EVIDENCE / SOURCE</p>
        <h2>{{ selected.title }}</h2>
        <el-tag v-if="selected.source_kind === 'derived_entity'" type="info">
          派生概念，不是独立原始网页
        </el-tag>
        <dl v-if="sourceFields.length" class="source-fields">
          <div v-for="f in sourceFields" :key="f.label">
            <dt>{{ f.label }}</dt>
            <dd>{{ f.value }}</dd>
          </div>
        </dl>
        <p v-else class="evidence-fulltext">{{ selected.text }}</p>
        <div class="source-actions">
          <RouterLink v-if="entityPath(selected)" :to="entityPath(selected)!" @click="open = false">
            查看相关详情 ↗
          </RouterLink>
          <a
            v-if="safeUrl(selected.source_url)"
            :href="safeUrl(selected.source_url)!"
            target="_blank"
            rel="noopener noreferrer"
          >
            打开来源网页 ↗
          </a>
        </div>
        <p class="subtle-notice">
          {{
            safeUrl(selected.source_url)
              ? '来源内容可能已有变化，请核对官方最新发布。'
              : '这条资料来自历史图谱，没有可核验的原始网页链接。'
          }}
        </p>
        <details class="source-details">
          <summary>记录与版本标识</summary>
          <p>记录：{{ selected.source_record_id }}</p>
          <p>字段：{{ selected.field_path }}</p>
          <p>版本：{{ selected.data_version }}</p>
          <p>证据：{{ selected.evidence_id }}</p>
          <pre v-if="sourceFields.length" class="raw-evidence">{{ selected.text }}</pre>
        </details>
      </template>
    </el-drawer>
  </div>
</template>
