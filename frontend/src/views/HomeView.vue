<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { data, type Page } from '../api'
import AppIcon from '../components/AppIcon.vue'
import { useChatStore } from '../stores/chat'

const router = useRouter()
const chat = useChatStore()
const keyword = ref('')
const kind = ref<'universities' | 'majors' | 'chat'>('universities')
const universities = ref<number | null>(null)
const majors = ref<number | null>(null)

function search(value = keyword.value, target = kind.value) {
  const trimmed = value.trim()
  if (target === 'chat') {
    if (trimmed) chat.draft = trimmed
    router.push('/chat')
    return
  }
  router.push({ path: '/' + target, query: trimmed ? { q: trimmed } : {} })
}

onMounted(async () => {
  const values = await Promise.allSettled([
    data<Page>('/universities', { limit: 1 }),
    data<Page>('/majors', { limit: 1 }),
  ])
  if (values[0].status === 'fulfilled') universities.value = values[0].value.total_count ?? null
  if (values[1].status === 'fulfilled') majors.value = values[1].value.total_count ?? null
})
</script>

<template>
  <section class="home-page">
    <div class="home-hero">
      <div class="hero-copy">
        <p class="eyebrow"><span class="eyebrow-dot"></span>AGENTIC GRAPHRAG 3.0 · EXPLORE &amp; VERIFY</p>
        <h1>
          让每一次选校，<br />
          都有据<span class="accent-word">可循。</span>
        </h1>
        <p class="hero-description">
          连接全国高校、专业开设、历史录取与一分一段表。支持 BGE 混合语义泛化、多步 Agentic 工具编排与独立声明级事实核验。
        </p>

        <div class="hero-search">
          <div class="search-tabs" role="tablist" aria-label="首页搜索模式">
            <button type="button" role="tab" :aria-selected="kind === 'universities'" :class="{ active: kind === 'universities' }" @click="kind = 'universities'">
              <AppIcon name="school" :size="14" />
              <span>找大学</span>
            </button>
            <button type="button" role="tab" :aria-selected="kind === 'majors'" :class="{ active: kind === 'majors' }" @click="kind = 'majors'">
              <AppIcon name="major" :size="14" />
              <span>查专业</span>
            </button>
            <button type="button" role="tab" :aria-selected="kind === 'chat'" :class="{ active: kind === 'chat' }" @click="kind = 'chat'">
              <AppIcon name="sparkles" :size="14" />
              <span>问 AI 助手</span>
            </button>
          </div>

          <form @submit.prevent="search()">
            <AppIcon :name="kind === 'chat' ? 'sparkles' : 'search'" :size="18" />
            <input
              v-model="keyword"
              aria-label="首页搜索"
              :placeholder="
                kind === 'universities'
                  ? '输入高校名称，如 浙江大学、南京大学'
                  : kind === 'majors'
                    ? '输入专业名称，如 临床医学、人工智能'
                    : '直接提问，如 我想学自动驾驶有哪些本科专业？'
              "
            />
            <button type="submit" class="primary-button">
              <span>{{ kind === 'chat' ? '开始问答' : '开始探索' }}</span>
              <AppIcon name="arrow-up-right" :size="15" />
            </button>
          </form>

          <div class="search-examples">
            <span>热门试试：</span>
            <button type="button" @click="search('浙江大学', 'universities')">浙江大学</button>
            <button type="button" @click="search('临床医学', 'majors')">临床医学</button>
            <button type="button" @click="search('我想学自动驾驶感知算法，国内有哪些本科专业有相关培养内容？', 'chat')">
              自动驾驶选专业 ✧
            </button>
            <button type="button" @click="search('前身叫华南工学院的学校和东南大学对比，有哪些共同学科与办学特色？', 'chat')">
              曾用名跨校对比 ✧
            </button>
          </div>
        </div>
      </div>

      <div class="atlas-art" aria-hidden="true">
        <div class="orbit"></div>
        <div class="orbit orbit-b"></div>
        <svg viewBox="0 0 420 400" class="atlas-lines">
          <path d="M95 110L235 65L320 180L230 290L85 260L95 110L320 180M95 110L230 290M85 260L320 180M235 65L230 290" />
        </svg>
        <div class="atlas-node node-school">
          <small>UNIVERSITY · 2,889</small>
          <span>高校图谱</span>
          <b>地域 · 层次 · 校史</b>
        </div>
        <div class="atlas-node node-major">
          <small>HYBRID · 36,867</small>
          <span>专业泛化</span>
          <b>FTS5 + BGE + Qwen3</b>
        </div>
        <div class="atlas-node node-path">
          <small>CLAIM VERIFIER</small>
          <span>声明级核验</span>
          <b>本地 NLI + 数值守卫</b>
        </div>
        <div class="atlas-node node-fact">
          知识连接决策
          <strong>每一条结论可溯源</strong>
          <small>AGENTIC GRAPHRAG 3.0</small>
        </div>
      </div>
    </div>

    <div class="overview-strip">
      <div class="kpi-tile">
        <strong>{{ universities?.toLocaleString() || '2,889' }}</strong>
        <span>全国高校基础目录</span>
        <small>覆盖省市 · 985/211/双一流</small>
      </div>
      <div class="kpi-tile">
        <strong>{{ majors?.toLocaleString() || '3,217' }}</strong>
        <span>专业概念与 26,014 开设实例</span>
        <small>36,867 条上下文稠密向量</small>
      </div>
      <div class="kpi-tile">
        <strong>142万+</strong>
        <span>知识图谱节点 · 278万关系</span>
        <small>含 132 万条历史录取记录</small>
      </div>
      <div class="kpi-tile">
        <strong>449 份</strong>
        <span>历史一分一段分布原表</span>
        <small>严格历史快照 · 零概率编造</small>
      </div>
    </div>

    <div class="section-heading">
      <div>
        <p class="eyebrow"><span class="eyebrow-dot"></span>YOUR EXPLORATION STARTS HERE</p>
        <h2>三大核心工作区</h2>
      </div>
      <span>不同入口，连接同一份可核验知识网络</span>
    </div>

    <div class="feature-grid">
      <RouterLink to="/chat" class="feature-card feature-dark">
        <div class="feature-head">
          <span class="feature-icon"><AppIcon name="sparkles" :size="20" /></span>
          <span class="feature-index">01 / AGENTIC AI</span>
        </div>
        <h3>Agentic GraphRAG 问答</h3>
        <p>自主编排 6 个只读图谱与混合向量工具，实时展示推理子图与逐句 NLI 事实核验，支持跨会话双层长期记忆。</p>
        <span class="feature-cta">进入 AI 工作台 <AppIcon name="arrow-right" :size="14" /></span>
      </RouterLink>

      <RouterLink to="/universities" class="feature-card">
        <div class="feature-head">
          <span class="feature-icon"><AppIcon name="school" :size="20" /></span>
          <span class="feature-index">02 / UNIVERSITY</span>
        </div>
        <h3>遇见理想大学</h3>
        <p>按省份、城市与 985 / 211 / 双一流属性组合筛选，深入浏览高校简介、已导入专业开设与关联学科。</p>
        <span class="feature-cta">浏览高校目录 <AppIcon name="arrow-right" :size="14" /></span>
      </RouterLink>

      <RouterLink to="/majors" class="feature-card">
        <div class="feature-head">
          <span class="feature-icon"><AppIcon name="major" :size="20" /></span>
          <span class="feature-index">03 / MAJOR</span>
        </div>
        <h3>发现专业的可能</h3>
        <p>区分通用专业概念与校内实际开设实例，快速定位培养层次、学制、学科归属与真实开设院校名单。</p>
        <span class="feature-cta">探索专业目录 <AppIcon name="arrow-right" :size="14" /></span>
      </RouterLink>
    </div>

    <div class="archive-discovery">
      <RouterLink to="/map">
        <span class="archive-tag"><AppIcon name="map" :size="13" /> ATLAS</span>
        <strong>全国高校地图 ↗</strong>
        <small>从省份到城市，以热力图与比例条洞察全国高校地理分布。</small>
      </RouterLink>
      <RouterLink to="/scores">
        <span class="archive-tag"><AppIcon name="scores" :size="13" /> ADMISSION</span>
        <strong>历史录取分数 ↗</strong>
        <small>按真实覆盖条件联动检索高校分与专业分，同口径查看历年趋势。</small>
      </RouterLink>
      <RouterLink to="/fractional">
        <span class="archive-tag"><AppIcon name="fractional" :size="13" /> DISTRIBUTION</span>
        <strong>一分一段原表 ↗</strong>
        <small>浏览 449 份历史分数分布表，核对本段人数、累计位次与原始字段。</small>
      </RouterLink>
      <RouterLink to="/graph">
        <span class="archive-tag"><AppIcon name="graph" :size="13" /> GRAPH STUDIO</span>
        <strong>知识图谱探索 ↗</strong>
        <small>围绕任意高校或专业展开关系邻居，区分原始关系与推导路径。</small>
      </RouterLink>
    </div>
  </section>
</template>
