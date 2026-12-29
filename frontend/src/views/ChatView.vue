<script setup lang="ts">
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { data, type Entity, type Items } from '../api'
import { starters, type GraphConditions, type RagStatus, type SubgraphNode } from '../chat'
import { useAuthStore } from '../stores/auth'
import { useChatStore } from '../stores/chat'
import RagAnswerView from '../components/RagAnswerView.vue'
import SubgraphView from '../components/SubgraphView.vue'

const route = useRoute(),
  router = useRouter(),
  auth = useAuthStore(),
  chat = useChatStore()
const status = ref<RagStatus>(),
  statusError = ref(false),
  now = ref(Date.now()),
  tail = ref<HTMLElement>(),
  composer = ref<HTMLTextAreaElement>(),
  contextError = ref(''),
  confirmClear = ref(false)
const memoryMinutes = computed(() => Math.round((status.value?.memory_ttl_seconds ?? 7200) / 60))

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
const toolkitOpen = ref(false)
const toolkitError = ref('')
const toolkit = ref<HTMLElement>()

// 按数据库提供的可用组合选择省份、年份、科类与层次。
type FractionalOption = { table_id: string; province_name: string; year: number; category: string; degree: string }
const fractionalOptions = ref<FractionalOption[]>([])
const fracProvince = ref('')
const fracYear = ref('')
const fracCategory = ref('')
const fracDegree = ref('')
const fracScore = ref('600')
const fracLinkage = ref(true)
const fracProvinces = computed(() => [...new Set(fractionalOptions.value.map(t => t.province_name))])
const fracYears = computed(() => [...new Set(fractionalOptions.value.filter(t => t.province_name === fracProvince.value).map(t => String(t.year)))].sort().reverse())
const fracCategories = computed(() => [...new Set(fractionalOptions.value.filter(t => t.province_name === fracProvince.value && String(t.year) === fracYear.value).map(t => t.category))])
const fracDegrees = computed(() => [...new Set(fractionalOptions.value.filter(t => t.province_name === fracProvince.value && String(t.year) === fracYear.value && t.category === fracCategory.value).map(t => t.degree))])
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

let timer: ReturnType<typeof setInterval>,
  contextGeneration = 0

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
  if (range && (!/^(?:(?:>=|<=|≥|≤)\s*\d{1,3}(?:\.\d+)?|\d{1,3}(?:\.\d+)?(?:\s*[-~～至到]\s*\d{1,3}(?:\.\d+)?)?)$/.test(range)
    || !hopScoreProvince.value.trim() || !/^20[12]\d$/.test(hopYear.value) || !hopCategory.value.trim()
    || (hopScoreScope.value === 'major' && !hopMajor.value.trim()))) {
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
  preset(`查询一分一段，生源地为${fracProvince.value}，${fracYear.value}年，考生类别为${fracCategory.value}，${fracDegree.value}，${score}分${fracLinkage.value ? '，并查看同位次附近历史高校' : ''}。`)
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
    hopScoreRange.value = min != null && max != null ? (min === max ? String(min) : `${min}-${max}`) : min != null ? `≥${min}` : max != null ? `≤${max}` : ''
  }
  toolkitError.value = ''
  toolkitOpen.value = true
  nextTick(() => toolkit.value?.scrollIntoView({ block: 'nearest' }))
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
  () => chat.turns.map((t) => t.status).join(','),
  () => nextTick(() => tail.value?.scrollIntoView({ behavior: 'smooth', block: 'end' })),
)

watch(
  () => [route.query.entity_id, route.query.type, route.query.intent],
  async () => {
    const owner = ++contextGeneration,
      id = String(route.query.entity_id || ''),
      type = String(route.query.type || 'University')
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
      if (!chat.pending && (changed || !chat.draft.trim()))
        chat.draft =
          route.query.intent === 'location'
            ? e.name + '在哪里？'
            : `请根据历史资料，简要介绍${e.name}${e.type === 'University' ? '的办学特色' : '的培养内容'}。`
    } catch {
      if (owner === contextGeneration)
        contextError.value = '暂时无法确认这条资料，请从详情页重试或直接填写完整名称。'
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
        <p class="eyebrow">GRAPHRAG 2.0 · MULTI-HOP · VERIFY</p>
        <h1>图谱多跳推理，让答案有据且可视。</h1>
        <p>支持多跳选校、跨校对比、曾用名反查和历史位次查询。点击引用可核对记录与原文。</p>
      </div>
      <el-button v-if="chat.turns.length || chat.hasConversation" :disabled="chat.pending" @click="confirmClear = true">
        清空对话
      </el-button>
    </header>

    <div class="chat-service-line">
      <span class="live-dot"></span>
      <template v-if="status && !statusError">
        {{
          status.indexes_ready && status.local_models_present
            ? '图谱与混合检索已就绪'
            : '部分检索能力受限，可核对仍可用的历史资料'
        }}
        <span>· {{ status.evidence_count.toLocaleString() }} 条文本证据 · 142万图谱节点 · 449张一分一段表</span>
      </template>
      <template v-else>
        问答状态暂未确认 <button class="text-button" @click="refreshStatus">重新检查</button>
      </template>
    </div>

    <el-alert v-if="contextError" :title="contextError" type="warning" :closable="false" />

    <div class="chat-workspace">
      <div class="chat-conversation">
        <template v-if="!chat.turns.length">
          <div class="chat-welcome">
            <span class="welcome-symbol" aria-hidden="true">✧</span>
            <h2>从一个多跳或对比问题开始</h2>
            <p>
              可直接点击下方示例或使用右侧<strong>多跳选校 / 一分一段联动</strong>快捷构造器，<br />
              查询时可查看检索进度和图谱子图，答案在核验完成后显示。
            </p>
          </div>
          <div class="starter-grid">
            <button v-for="s in starters" :key="s.label" @click="preset(s.question)">
              <span>{{ s.label }} <i aria-hidden="true">↗</i></span>
              <strong>{{ s.question }}</strong>
              <small>{{ s.hint }}</small>
            </button>
          </div>
          <p class="starter-tip">点击示例仅填入输入框，可修改条件后再发送。</p>
        </template>

        <article v-for="turn in chat.turns" :key="turn.id" class="chat-turn">
          <div class="user-question">
            <span>你<span v-if="turn.context"> · {{ turn.context.name }}</span></span>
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
                  已用 {{ Math.floor((now - turn.started) / 1000) }} 秒
                  <template v-if="turn.liveEvidence?.length">
                    · 已召回 {{ turn.liveEvidence.length }} 条证据
                  </template>
                  <template v-else-if="now - turn.started > 12000">
                    · 首次加载本地模型可能稍慢，请勿重复发送。
                  </template>
                </p>
              </div>
            </div>
            <p v-if="turn.rewrittenQuery" class="rewrite-pill">
              已结合上文实体改写为：<strong>{{ turn.rewrittenQuery }}</strong>
            </p>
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
            <h3>这次没能完成回答</h3>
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
              <RouterLink to="/universities">先浏览资料 ↗</RouterLink>
            </div>
            <small v-if="turn.error.requestId">诊断编号：{{ turn.error.requestId }}</small>
          </div>
        </article>
        <div ref="tail" />
      </div>

      <aside ref="toolkit" class="chat-guide">
        <details :open="toolkitOpen" @toggle="toolkitOpen = ($event.target as HTMLDetailsElement).open">
        <summary>编辑选校与分段条件</summary>
        <p v-if="toolkitError" class="toolkit-error" role="alert">{{ toolkitError }}</p>

        <div class="toolkit-card">
          <b>多跳条件选校</b>
          <p>跨地区、层次、专业与历史分数段联合筛选</p>
          <div class="toolkit-fields">
            <input v-model="hopProvince" type="text" placeholder="学校所在地，如 江苏" aria-label="学校所在地" />
            <input v-model="hopHonor" type="text" placeholder="层次，如 211 / 双一流" aria-label="办学层次" />
            <input v-model="hopMajor" type="text" placeholder="专业全称，如 国际经济与贸易" aria-label="专业名称" />
            <input v-model="hopDiscipline" type="text" placeholder="学科名称（可选）" aria-label="学科名称" />
            <input v-model="hopScoreRange" type="text" placeholder="历史分数段（可选），如 600-640" aria-label="历史分数段" />
            <template v-if="hopScoreRange.trim()">
              <select v-model="hopScoreScope" aria-label="分数口径"><option value="school">院校最低分</option><option value="major">专业最低分</option></select>
              <input v-model="hopScoreProvince" placeholder="生源地" aria-label="录取生源地" />
              <input v-model="hopYear" inputmode="numeric" placeholder="年份" aria-label="历史录取年份" />
              <input v-model="hopCategory" placeholder="考生类别，如 物理类" aria-label="历史录取类别" />
              <input v-model="hopBatch" placeholder="批次（可选）" aria-label="历史录取批次" />
            </template>
          </div>
          <div class="toolkit-actions">
            <button type="button" class="toolkit-btn ghost" @click="applyMultiHopBuilder(false)">
              填入问句
            </button>
            <button type="button" class="toolkit-btn" :disabled="chat.pending" @click="applyMultiHopBuilder(true)">
              立即推理 ↑
            </button>
          </div>
        </div>

        <div class="toolkit-card">
          <b>一分一段历史位次联动</b>
          <p>查历史分段累计位次，并联动同位次附近历史高校</p>
          <div class="toolkit-fields two-col">
            <select v-model="fracProvince" aria-label="一分一段省份" @change="changeFractional('province')"><option value="">选择生源地</option><option v-for="p in fracProvinces" :key="p">{{ p }}</option></select>
            <select v-model="fracYear" aria-label="一分一段年份" @change="changeFractional('year')"><option value="">选择年份</option><option v-for="y in fracYears" :key="y">{{ y }}</option></select>
            <select v-model="fracCategory" aria-label="一分一段科类" @change="changeFractional('category')"><option value="">选择科类</option><option v-for="c in fracCategories" :key="c">{{ c }}</option></select>
            <select v-model="fracDegree" aria-label="一分一段层次"><option value="">选择层次</option><option v-for="d in fracDegrees" :key="d">{{ d }}</option></select>
            <input v-model="fracScore" type="text" placeholder="分数，如 600" aria-label="分数" />
          </div>
          <label class="toolkit-checkbox"><input v-model="fracLinkage" type="checkbox" /> 同时查看附近历史位次的院校</label>
          <p v-if="fractionalLoading">正在读取可用历史分段表</p>
          <button v-if="fractionalFailed" type="button" class="text-button" @click="loadFractionalOptions">重新加载分段表</button>
          <div class="toolkit-actions">
            <button type="button" class="toolkit-btn ghost" @click="applyFractionalBuilder(false)">
              填入问句
            </button>
            <button type="button" class="toolkit-btn" :disabled="chat.pending" @click="applyFractionalBuilder(true)">
              立即查询 ↑
            </button>
          </div>
          <RouterLink to="/fractional">查看完整一分一段表 ↗</RouterLink>
        </div>

        </details>
      </aside>
    </div>

    <form class="chat-composer" @submit.prevent="send">
      <div v-if="chat.context" class="question-context">
        <span>提问对象：{{ chat.context.name }}</span>
        <button type="button" @click="clearContext" :disabled="chat.pending">移除限定 ×</button>
      </div>
      <label class="sr-only" for="question-input">你的问题</label>
      <textarea
        id="question-input"
        ref="composer"
        v-model="chat.draft"
        rows="3"
        maxlength="300"
        placeholder="例如：江苏省有哪些211高校开设国际经济与贸易专业？或追问“对比它和复旦大学的共同学科”。"
        :disabled="chat.pending"
        @keydown="keyboard"
      />
      <div class="composer-bottom">
        <div class="composer-meta">
          <span>Enter 发送 · Shift + Enter 换行 <small>{{ chat.draft.length }} / 300</small></span>
          <label class="multiturn-toggle">
            <input v-model="chat.multiTurn" type="checkbox" :disabled="chat.pending" />
            <span>启用会话记忆</span>
          </label>
        </div>
        <button v-if="!auth.user" type="button" class="primary-button" @click="login">登录后提问 ↗</button>
        <button v-else type="submit" class="primary-button" :disabled="!valid || chat.pending">
          {{ chat.pending ? '正在处理…' : '发送问题 ↑' }}
        </button>
      </div>
      <p>
        会话记忆保存上一轮已核对的实体，供追问时使用，保留 {{ memoryMinutes }} 分钟。历史资料以引用为准。
      </p>
    </form>

    <el-dialog v-model="confirmClear" title="清空当前对话？" width="min(420px, 92vw)">
      <p>将清空本页问答和服务端保存的本对话实体记忆。</p>
      <p v-if="chat.clearError" role="alert">{{ chat.clearError }}</p>
      <template #footer>
        <el-button :disabled="chat.clearing" @click="confirmClear = false">保留记录</el-button>
        <el-button type="primary" :loading="chat.clearing" @click="clearConversation">
          确认清空
        </el-button>
      </template>
    </el-dialog>
  </section>
</template>
