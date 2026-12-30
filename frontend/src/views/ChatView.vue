<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { data, type Entity, type Items } from '../api'
import {
  starters,
  TOOL_LABELS,
  type AnswerMode,
  type GraphConditions,
  type RagStatus,
  type SubgraphNode,
} from '../chat'
import AppIcon from '../components/AppIcon.vue'
import RagAnswerView from '../components/RagAnswerView.vue'
import SubgraphView from '../components/SubgraphView.vue'
import { useAuthStore } from '../stores/auth'
import { useChatStore } from '../stores/chat'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const chat = useChatStore()

const status = ref<RagStatus>()
const statusError = ref(false)
const now = ref(Date.now())
const tail = ref<HTMLElement>()
const composer = ref<HTMLTextAreaElement>()
const contextError = ref('')
const confirmClear = ref(false)
const railTab = ref<'memory' | 'builder'>('memory')
const memoryMinutes = computed(() => Math.round((status.value?.memory_ttl_seconds ?? 7200) / 60))

const answerModes: Array<{ value: AnswerMode; label: string; tip: string }> = [
  { value: 'auto', label: '智能路由', tip: '常规快路径，复杂跨界/个人偏好自动升级 Agent' },
  { value: 'agentic', label: 'Agentic 多步', tip: '启用 6 个只读工具自主规划与并行取证' },
  { value: 'synthesis', label: '归纳 + 核验', tip: '自然语言归纳并执行本地 NLI 声明级核验' },
  { value: 'extractive', label: '仅原文摘录', tip: '严格返回档案原文片段，零生成改写' },
]

async function clearConversation() {
  if (await chat.clear()) confirmClear.value = false
}

// 多跳选校快捷构造器状态
const hopProvince = ref('江苏')
const hopHonor = ref('211')
const hopMajor = ref('国际经济与贸易')
const hopScoreRange = ref('')
const hopScoreScope = ref<'school' | 'major'>('major')
const hopScoreProvince = ref('')
const hopYear = ref('')
const hopCategory = ref('')
const hopBatch = ref('')
const hopDiscipline = ref('')
const toolkitError = ref('')
const railEl = ref<HTMLElement>()

type FractionalOption = {
  table_id: string
  province_name: string
  year: number
  category: string
  degree: string
}
const fractionalOptions = ref<FractionalOption[]>([])
const fracProvince = ref('')
const fracYear = ref('')
const fracCategory = ref('')
const fracDegree = ref('')
const fracScore = ref('600')
const fracLinkage = ref(true)
const fracProvinces = computed(() => [...new Set(fractionalOptions.value.map((t) => t.province_name))])
const fracYears = computed(() =>
  [...new Set(fractionalOptions.value.filter((t) => t.province_name === fracProvince.value).map((t) => String(t.year)))]
    .sort()
    .reverse(),
)
const fracCategories = computed(() => [
  ...new Set(
    fractionalOptions.value
      .filter((t) => t.province_name === fracProvince.value && String(t.year) === fracYear.value)
      .map((t) => t.category),
  ),
])
const fracDegrees = computed(() => [
  ...new Set(
    fractionalOptions.value
      .filter(
        (t) =>
          t.province_name === fracProvince.value &&
          String(t.year) === fracYear.value &&
          t.category === fracCategory.value,
      )
      .map((t) => t.degree),
  ),
])
const fractionalLoading = ref(false)
const fractionalFailed = ref(false)

async function loadFractionalOptions() {
  fractionalLoading.value = true
  fractionalFailed.value = false
  try {
    fractionalOptions.value = (await data<Items<FractionalOption>>('/fractional/coverage')).items
    fracProvince.value ||= fracProvinces.value.includes('北京') ? '北京' : fracProvinces.value[0] || ''
    fracYear.value ||= fracYears.value[0] || ''
    fracCategory.value ||= fracCategories.value[0] || ''
    fracDegree.value ||= fracDegrees.value[0] || ''
  } catch {
    fractionalFailed.value = true
  } finally {
    fractionalLoading.value = false
  }
}

function changeFractional(level: 'province' | 'year' | 'category') {
  if (level === 'province') fracYear.value = fracYears.value[0] || ''
  if (level !== 'category') fracCategory.value = fracCategories.value[0] || ''
  fracDegree.value = fracDegrees.value[0] || ''
}

let timer: ReturnType<typeof setInterval>
let contextGeneration = 0

const valid = computed(() => chat.draft.trim().length >= 2 && chat.draft.trim().length <= 300)

async function refreshStatus() {
  statusError.value = false
  try {
    status.value = await data<RagStatus>('/rag/status')
  } catch {
    statusError.value = true
  }
}

function login() {
  router.push({ path: '/login', query: { redirect: route.fullPath } })
}

function preset(question: string) {
  if (chat.context) clearContext()
  chat.draft = question
  nextTick(() => composer.value?.focus())
}

function applyMultiHopBuilder(autoSend = false) {
  toolkitError.value = ''
  const range = hopScoreRange.value.trim()
  if (
    range &&
    (!/^(?:(?:>=|<=|≥|≤)\s*\d{1,3}(?:\.\d+)?|\d{1,3}(?:\.\d+)?(?:\s*[-~～至到]\s*\d{1,3}(?:\.\d+)?)?)$/.test(range) ||
      !hopScoreProvince.value.trim() ||
      !/^20[12]\d$/.test(hopYear.value) ||
      !hopCategory.value.trim() ||
      (hopScoreScope.value === 'major' && !hopMajor.value.trim()))
  ) {
    toolkitError.value = '请填写有效分数、年份、生源地和考生类别。查专业分时还需填写专业全称。'
    return
  }
  const parts = [`有哪些${hopHonor.value.trim()}高校`]
  if (hopProvince.value.trim()) parts.push(`学校所在地为${hopProvince.value.trim()}`)
  if (hopMajor.value.trim()) parts.push(`开设${hopMajor.value.trim()}专业`)
  if (hopDiscipline.value.trim()) parts.push(`关联${hopDiscipline.value.trim()}学科`)
  if (range) {
    parts.push(`生源地为${hopScoreProvince.value.trim()}`, `${hopYear.value}年`, `考生类别为${hopCategory.value.trim()}`)
    const bound = /^(>=|<=|≥|≤)\s*(.+)$/.exec(range)
    const value = bound ? `${bound[2]}分${['>=', '≥'].includes(bound[1]) ? '及以上' : '及以下'}` : `${range}分`
    parts.push(`${hopScoreScope.value === 'major' ? '专业' : '院校'}最低分为${value}`)
    if (hopBatch.value.trim()) parts.push(`批次为${hopBatch.value.trim()}`)
  }
  preset(parts.join('，') + '？')
  if (autoSend) send()
}

function applyFractionalBuilder(autoSend = false) {
  toolkitError.value = ''
  const score = Number(fracScore.value)
  if (!fracDegree.value || !/^\d{1,3}(?:\.\d+)?$/.test(fracScore.value) || score > 900) {
    toolkitError.value = '请选择一张历史分段表，并填写 0 到 900 之间的分数。'
    return
  }
  preset(
    `查询一分一段，生源地为${fracProvince.value}，${fracYear.value}年，考生类别为${fracCategory.value}，${fracDegree.value}，${score}分${
      fracLinkage.value ? '，并查看同位次附近历史高校' : ''
    }。`,
  )
  if (autoSend) send()
}

function editConditions(conditions: GraphConditions) {
  if (conditions.operation === 'fractional_linkage') {
    fracProvince.value = conditions.score_province_name || ''
    fracYear.value = String(conditions.year || '')
    fracCategory.value = conditions.category || ''
    fracDegree.value = conditions.degree || ''
    fracScore.value = String(conditions.score_exact ?? '')
    fracLinkage.value = conditions.rank_linkage ?? false
  } else {
    hopProvince.value = conditions.province_name || conditions.city_name || ''
    hopHonor.value = conditions.honors?.join('、') || ''
    hopMajor.value = conditions.major_name || ''
    hopDiscipline.value = conditions.discipline_name || ''
    hopScoreProvince.value = conditions.score_province_name || ''
    hopYear.value = String(conditions.year || '')
    hopCategory.value = conditions.category || ''
    hopBatch.value = conditions.batch || ''
    hopScoreScope.value = conditions.score_scope || (conditions.major_name ? 'major' : 'school')
    const { score_min: min, score_max: max } = conditions
    hopScoreRange.value =
      min != null && max != null
        ? min === max
          ? String(min)
          : `${min}-${max}`
        : min != null
          ? `≥${min}`
          : max != null
            ? `≤${max}`
            : ''
  }
  toolkitError.value = ''
  railTab.value = 'builder'
  nextTick(() => railEl.value?.scrollIntoView({ block: 'nearest' }))
}

function askPrompt(question: string) {
  chat.draft = question
  send()
}

function followUpFromNode(node: SubgraphNode) {
  if (/^[a-f0-9-]{36}$/i.test(node.id)) {
    chat.context = { entity_id: node.id, name: node.name, type: node.type }
  }
  chat.draft =
    node.type === 'University'
      ? `请结合图谱和简介，介绍${node.name}的地域、关联学科与办学特色。`
      : `请沿图谱查看${node.name}的学科层级与开设高校情况。`
  nextTick(() => composer.value?.focus())
}

async function send() {
  if (!valid.value || chat.pending) return
  if (!auth.user) {
    login()
    return
  }
  await chat.send()
}

function keyboard(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    send()
  }
}

function edit(turn: (typeof chat.turns)[number]) {
  chat.context = turn.context ? { ...turn.context } : undefined
  chat.draft = turn.question
  router.replace({ path: '/chat' })
  nextTick(() => composer.value?.focus())
}

watch(
  () => chat.turns.map((t) => `${t.status}:${t.agentSteps?.length || 0}`).join(','),
  () => nextTick(() => tail.value?.scrollIntoView({ behavior: 'smooth', block: 'end' })),
)

watch(
  () => [route.query.entity_id, route.query.type, route.query.intent],
  async () => {
    const owner = ++contextGeneration
    const id = String(route.query.entity_id || '')
    const type = String(route.query.type || 'University')
    contextError.value = ''
    if (!id) return
    if (!/^[a-f0-9-]{36}$/i.test(id)) {
      contextError.value = '所选资料标识无效，请从详情页重新进入。'
      return
    }
    try {
      const e = await data<Entity>((type === 'University' ? '/universities/' : '/majors/') + id)
      if (owner !== contextGeneration) return
      const changed = chat.context?.entity_id !== e.entity_id
      chat.context = { entity_id: e.entity_id, name: e.name, type: e.type }
      if (!chat.pending && (changed || !chat.draft.trim())) {
        chat.draft =
          route.query.intent === 'location'
            ? e.name + '在哪里？'
            : `请根据历史资料，简要介绍${e.name}${e.type === 'University' ? '的办学特色' : '的培养内容'}。`
      }
    } catch {
      if (owner === contextGeneration) {
        contextError.value = '暂时无法确认这条资料，请从详情页重试或直接填写完整名称。'
      }
    }
  },
  { immediate: true },
)

function clearContext() {
  contextGeneration++
  chat.context = undefined
  router.replace({ path: '/chat' })
}

onMounted(() => {
  refreshStatus()
  loadFractionalOptions()
  if (!auth.user) railTab.value = 'builder'
  timer = setInterval(() => (now.value = Date.now()), 1000)
})
onBeforeUnmount(() => {
  clearInterval(timer)
  contextGeneration++
})
</script>

<template>
  <section class="chat-page">
    <header class="chat-page-heading">
      <div>
        <p class="eyebrow"><span class="eyebrow-dot"></span>AGENTIC GRAPHRAG 3.0 · HYBRID · VERIFY · MEMORY</p>
        <h1>可验证的高校知识智能工作台</h1>
        <p>混合向量泛化、6 工具自主图谱编排、本地 NLI 声明核验与透明双层记忆。</p>
      </div>
      <button
        v-if="chat.turns.length || chat.hasConversation"
        type="button"
        class="ghost-button"
        :disabled="chat.pending"
        @click="confirmClear = true"
      >
        <AppIcon name="trash" :size="14" />
        <span>清空当前对话</span>
      </button>
    </header>

    <div class="chat-service-bar">
      <span class="live-dot"></span>
      <template v-if="status && !statusError">
        <strong>
          {{
            status.indexes_ready && status.local_models_present
              ? '图谱、BGE 混合向量与 Agentic 引擎已就绪'
              : '部分检索能力受限，可核对仍可用的历史资料'
          }}
        </strong>
        <div class="chat-service-metrics">
          <span class="chat-metric-pill">{{ status.evidence_count.toLocaleString() }} 条文本证据</span>
          <span v-if="status.catalog_vectors_ready" class="chat-metric-pill ready">36,867 目录向量</span>
          <span v-if="status.agentic_enabled" class="chat-metric-pill ready">Agentic 6 工具</span>
          <span class="chat-metric-pill">142万图谱节点</span>
        </div>
      </template>
      <template v-else-if="statusError">
        <span>问答引擎状态暂未确认</span>
        <button type="button" class="text-button" @click="refreshStatus">重新检查</button>
      </template>
      <template v-else>
        <span>正在检查图谱与 Agentic 引擎状态…</span>
      </template>
    </div>

    <el-alert v-if="contextError" :title="contextError" type="warning" :closable="false" />

    <div class="chat-workspace">
      <div class="chat-main-column">
        <div class="chat-conversation">
          <template v-if="!chat.turns.length">
            <div class="chat-welcome">
              <span class="welcome-symbol"><AppIcon name="sparkles" :size="24" /></span>
              <h2>从一个复杂多跳或跨领域问题开始</h2>
              <p>
                直接点击下方示例填入输入框，或使用右侧 <strong>长期记忆舱 / 选校构造器</strong> 发起精准推理。
              </p>
            </div>
            <div class="starter-grid">
              <button
                v-for="s in starters"
                :key="s.label"
                type="button"
                class="starter-card"
                @click="preset(s.question)"
              >
                <span class="starter-card-head">
                  <span>{{ s.label }}</span>
                  <AppIcon name="arrow-up-right" :size="14" />
                </span>
                <strong>{{ s.question }}</strong>
                <small>{{ s.hint }}</small>
              </button>
            </div>
            <p class="starter-tip">点击示例仅填入输入框，你可以自由修改省份、分数或切换右侧回答模式后再发送。</p>
          </template>

          <article v-for="turn in chat.turns" :key="turn.id" class="chat-turn">
            <div class="user-question">
              <span>你<span v-if="turn.context"> · 限定对象：{{ turn.context.name }}</span></span>
              <p>{{ turn.question }}</p>
            </div>

            <div
              v-if="turn.status === 'pending' || turn.status === 'streaming'"
              class="streaming-box"
              role="status"
              aria-live="polite"
            >
              <div class="assistant-wait">
                <span class="thinking-dots" aria-hidden="true"><i></i><i></i><i></i></span>
                <div>
                  <strong>{{ turn.stageLabel || '正在执行图谱推理与证据核对…' }}</strong>
                  <p>
                    已耗时 {{ Math.floor((now - turn.started) / 1000) }} 秒
                    <template v-if="turn.liveEvidence?.length">
                      · 已召回 {{ turn.liveEvidence.length }} 条证据
                    </template>
                    <template v-else-if="now - turn.started > 12000">
                      · 首次预热本地模型可能稍慢，请勿重复提交。
                    </template>
                  </p>
                </div>
              </div>
              <p v-if="turn.rewrittenQuery" class="rewrite-pill">
                <AppIcon name="history" :size="14" />
                <span>已结合上文实体改写为：<strong>{{ turn.rewrittenQuery }}</strong></span>
              </p>
              <div v-if="turn.agentSteps?.length" class="agent-steps-live">
                <div v-for="(step, idx) in turn.agentSteps" :key="idx" class="agent-step-row">
                  <span class="step-badge">Step {{ step.step }}</span>
                  <strong>{{ TOOL_LABELS[step.tool || ''] || step.tool }}</strong>
                  <small>+{{ step.evidence_added ?? 0 }} 条证据 · {{ Math.round(step.elapsed_ms) }} ms</small>
                </div>
              </div>
              <SubgraphView
                v-if="turn.liveSubgraph && turn.liveSubgraph.nodes.length > 0"
                :subgraph="turn.liveSubgraph"
                compact
              />
            </div>

            <RagAnswerView
              v-else-if="turn.result"
              :result="turn.result"
              @follow-up="followUpFromNode"
              @ask-prompt="askPrompt"
              @edit-conditions="editConditions"
            />

            <div v-else-if="turn.error" class="chat-error" role="alert">
              <h3>这次未能完成回答</h3>
              <p>{{ turn.error.message }}</p>
              <div>
                <el-button v-if="turn.error.login" type="primary" @click="login">重新登录</el-button>
                <el-button
                  v-if="turn.error.retryable"
                  :disabled="chat.pending || now < turn.error.retryAt"
                  @click="chat.send(turn)"
                >
                  {{
                    now < turn.error.retryAt
                      ? Math.ceil((turn.error.retryAt - now) / 1000) + ' 秒后可重试'
                      : '重试此问题'
                  }}
                </el-button>
                <el-button text @click="edit(turn)">修改问题</el-button>
                <RouterLink to="/universities">先浏览高校目录 ↗</RouterLink>
              </div>
              <small v-if="turn.error.requestId">诊断编号：{{ turn.error.requestId }}</small>
            </div>
          </article>
          <div ref="tail" />
        </div>

        <form class="chat-composer" @submit.prevent="send">
          <div v-if="chat.context" class="question-context">
            <span>限定资料对象：{{ chat.context.name }}</span>
            <button type="button" :disabled="chat.pending" @click="clearContext">移除限定 ×</button>
          </div>
          <label class="sr-only" for="question-input">你的问题</label>
          <textarea
            id="question-input"
            ref="composer"
            v-model="chat.draft"
            rows="3"
            maxlength="300"
            placeholder="例如：前身叫华南工学院的学校和东南大学对比，有哪些共同学科与办学特色？或输入“我是江苏物理类考生，615分…”建立长期偏好记忆。"
            :disabled="chat.pending"
            @keydown="keyboard"
          />

          <div class="composer-modes">
            <div class="mode-pills" role="radiogroup" aria-label="回答模式">
              <button
                v-for="m in answerModes"
                :key="m.value"
                type="button"
                class="mode-pill-btn"
                :class="{ active: chat.answerMode === m.value }"
                :title="m.tip"
                :disabled="chat.pending"
                @click="chat.answerMode = m.value"
              >
                {{ m.label }}
              </button>
            </div>

            <label class="multiturn-toggle">
              <input v-model="chat.multiTurn" type="checkbox" :disabled="chat.pending" />
              <span>启用双层记忆</span>
            </label>
          </div>

          <div class="composer-bottom">
            <div class="composer-meta">
              <span>Enter 发送 · Shift + Enter 换行</span>
              <span>{{ chat.draft.length }} / 300</span>
            </div>
            <button v-if="!auth.user" type="button" class="primary-button" @click="login">
              <span>登录后提问</span>
              <AppIcon name="arrow-up-right" :size="14" />
            </button>
            <button v-else type="submit" class="primary-button" :disabled="!valid || chat.pending">
              <AppIcon name="send" :size="14" />
              <span>{{ chat.pending ? '正在推理…' : '发送问题' }}</span>
            </button>
          </div>
          <p class="composer-footnote">
            短期会话实体保留 {{ memoryMinutes }} 分钟；第一人称考情偏好写入双时态长期记忆并可随时删除。历史快照不做录取概率预测。
          </p>
        </form>
      </div>

      <aside ref="railEl" class="chat-rail">
        <div class="rail-tabs" role="tablist" aria-label="工作台侧栏切换">
          <button
            type="button"
            role="tab"
            :aria-selected="railTab === 'memory'"
            :class="{ active: railTab === 'memory' }"
            @click="railTab = 'memory'"
          >
            <AppIcon name="brain" :size="14" />
            <span>长期记忆</span>
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="railTab === 'builder'"
            :class="{ active: railTab === 'builder' }"
            @click="railTab = 'builder'"
          >
            <AppIcon name="sliders" :size="14" />
            <span>选校工具</span>
          </button>
        </div>

        <div v-if="railTab === 'memory'">
          <div class="memory-card-head">
            <b>双层长期偏好记忆</b>
            <button
              v-if="auth.user && chat.longTermMemories.length"
              type="button"
              class="text-button"
              @click="chat.clearLongTermMemories()"
            >
              清空全部
            </button>
          </div>
          <p class="memory-card-desc">
            仅提取你明确说出的第一人称考情偏好；同项分数或偏好变更时采用双时态软失效（保留演进痕迹，不静默覆写）。
          </p>

          <template v-if="!auth.user">
            <p class="subtle-notice">登录后自动加载你的专属长期偏好记忆，支持随时查看与删除。</p>
            <button type="button" class="toolkit-btn" style="width: 100%; margin-top: 8px" @click="login">
              登录后管理记忆 ↗
            </button>
          </template>

          <template v-else>
            <div v-if="chat.longTermMemories.length" class="memory-list">
              <div
                v-for="m in chat.longTermMemories"
                :key="m.id"
                class="memory-item"
                :class="{ 'is-superseded': m.status === 'superseded' }"
              >
                <div>
                  <strong>
                    {{ m.display_label }}
                    <template v-if="m.status === 'superseded'"> · 已更替</template>
                  </strong>
                  <span>{{ m.fact_value }}</span>
                </div>
                <button
                  v-if="m.status === 'active'"
                  type="button"
                  class="memory-chip-del"
                  :aria-label="'删除记忆' + m.display_label"
                  @click="chat.deleteMemory(m.id)"
                >
                  <AppIcon name="x" :size="14" />
                </button>
              </div>
            </div>
            <p v-else class="subtle-notice">
              尚未记录偏好。可直接尝试提问：“我是江苏物理类考生，615分，对自动驾驶感兴趣，不考虑民办”。
            </p>

            <label class="memory-history-toggle" style="margin-top: 12px; cursor: pointer">
              <span>显示已更替的历史演进记录</span>
              <input v-model="chat.showMemoryHistory" type="checkbox" style="accent-color: var(--green)" />
            </label>
          </template>
        </div>

        <div v-else>
          <p v-if="toolkitError" class="toolkit-error" role="alert">{{ toolkitError }}</p>

          <div class="toolkit-block">
            <b>多跳条件选校</b>
            <p>跨地区、层次、专业与历史分数段联合筛选</p>
            <div class="toolkit-fields">
              <input v-model="hopProvince" type="text" placeholder="学校所在地，如 江苏" aria-label="学校所在地" />
              <input v-model="hopHonor" type="text" placeholder="层次，如 211 / 双一流" aria-label="办学层次" />
              <input v-model="hopMajor" type="text" placeholder="专业全称，如 国际经济与贸易" aria-label="专业名称" />
              <input v-model="hopDiscipline" type="text" placeholder="学科名称（可选）" aria-label="学科名称" />
              <input
                v-model="hopScoreRange"
                type="text"
                placeholder="历史分数段（可选），如 600-640"
                aria-label="历史分数段"
              />
              <template v-if="hopScoreRange.trim()">
                <select v-model="hopScoreScope" aria-label="分数口径">
                  <option value="school">院校最低分</option>
                  <option value="major">专业最低分</option>
                </select>
                <input v-model="hopScoreProvince" placeholder="生源地" aria-label="录取生源地" />
                <input v-model="hopYear" inputmode="numeric" placeholder="年份" aria-label="历史录取年份" />
                <input v-model="hopCategory" placeholder="考生类别，如 物理类" aria-label="历史录取类别" />
                <input v-model="hopBatch" placeholder="批次（可选）" aria-label="历史录取批次" />
              </template>
            </div>
            <div class="toolkit-actions">
              <button type="button" class="toolkit-btn ghost" @click="applyMultiHopBuilder(false)">填入问句</button>
              <button type="button" class="toolkit-btn" :disabled="chat.pending" @click="applyMultiHopBuilder(true)">
                立即推理 ↑
              </button>
            </div>
          </div>

          <div class="toolkit-block">
            <b>一分一段历史位次联动</b>
            <p>查历史分段累计位次，并联动同位次附近高校</p>
            <div class="toolkit-fields two-col">
              <select v-model="fracProvince" aria-label="一分一段省份" @change="changeFractional('province')">
                <option value="">选择生源地</option>
                <option v-for="p in fracProvinces" :key="p">{{ p }}</option>
              </select>
              <select v-model="fracYear" aria-label="一分一段年份" @change="changeFractional('year')">
                <option value="">选择年份</option>
                <option v-for="y in fracYears" :key="y">{{ y }}</option>
              </select>
              <select v-model="fracCategory" aria-label="一分一段科类" @change="changeFractional('category')">
                <option value="">选择科类</option>
                <option v-for="c in fracCategories" :key="c">{{ c }}</option>
              </select>
              <select v-model="fracDegree" aria-label="一分一段层次">
                <option value="">选择层次</option>
                <option v-for="d in fracDegrees" :key="d">{{ d }}</option>
              </select>
              <input v-model="fracScore" type="text" placeholder="分数，如 600" aria-label="分数" />
            </div>
            <label class="toolkit-checkbox">
              <input v-model="fracLinkage" type="checkbox" style="accent-color: var(--green)" />
              <span>同时查看附近历史位次的院校</span>
            </label>
            <p v-if="fractionalLoading">正在读取可用历史分段表…</p>
            <button v-if="fractionalFailed" type="button" class="text-button" @click="loadFractionalOptions">
              重新加载分段表
            </button>
            <div class="toolkit-actions">
              <button type="button" class="toolkit-btn ghost" @click="applyFractionalBuilder(false)">填入问句</button>
              <button type="button" class="toolkit-btn" :disabled="chat.pending" @click="applyFractionalBuilder(true)">
                立即查询 ↑
              </button>
            </div>
            <RouterLink to="/fractional" style="display: inline-block; margin-top: 10px; font-size: 12px">
              查看完整一分一段表 ↗
            </RouterLink>
          </div>
        </div>
      </aside>
    </div>

    <el-dialog v-model="confirmClear" title="清空当前对话？" width="min(420px, 92vw)">
      <p>将清空本页问答与服务端保存的短期会话实体焦点（不影响长期偏好记忆，长期记忆可在右侧单独管理）。</p>
      <p v-if="chat.clearError" role="alert">{{ chat.clearError }}</p>
      <template #footer>
        <el-button :disabled="chat.clearing" @click="confirmClear = false">保留记录</el-button>
        <el-button type="primary" :loading="chat.clearing" @click="clearConversation">确认清空</el-button>
      </template>
    </el-dialog>
  </section>
</template>
