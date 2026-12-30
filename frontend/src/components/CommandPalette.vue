<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { data, type Entity, type Items } from '../api'
import { useChatStore } from '../stores/chat'
import AppIcon, { type IconName } from './AppIcon.vue'

const open = defineModel<boolean>({ default: false })
const router = useRouter()
const chat = useChatStore()
const query = ref('')
const inputRef = ref<HTMLInputElement>()
const entities = ref<Entity[]>([])
const loading = ref(false)
const activeIndex = ref(0)
let timer: ReturnType<typeof setTimeout> | undefined
let gen = 0

interface QuickRoute {
  id: string
  label: string
  sub: string
  icon: IconName
  path: string
}

const quickRoutes: QuickRoute[] = [
  { id: 'r-chat', label: 'Agentic GraphRAG AI 问答', sub: '多步推理 · 声明核验', icon: 'sparkles', path: '/chat' },
  { id: 'r-univ', label: '高校目录检索', sub: '2,889 所高校多条件筛选', icon: 'school', path: '/universities' },
  { id: 'r-major', label: '专业目录查询', sub: '专业概念与校内开设实例', icon: 'major', path: '/majors' },
  { id: 'r-map', label: '全国高校地图', sub: '省市分布可视化', icon: 'map', path: '/map' },
  { id: 'r-scores', label: '历史录取分数', sub: '高校分与专业分原表', icon: 'scores', path: '/scores' },
  { id: 'r-frac', label: '一分一段表', sub: '449 份历史分段分布', icon: 'fractional', path: '/fractional' },
  { id: 'r-graph', label: '知识图谱探索', sub: '关系邻居交互图', icon: 'graph', path: '/graph' },
  { id: 'r-account', label: '个人中心与长期记忆', sub: '收藏、搜索历史与偏好', icon: 'user', path: '/account' },
]

const filteredRoutes = computed(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) return quickRoutes
  return quickRoutes.filter((r) => r.label.toLowerCase().includes(q) || r.sub.toLowerCase().includes(q))
})

const flatItems = computed(() => {
  const list: Array<{ key: string; run: () => void }> = []
  const q = query.value.trim()
  if (q.length >= 2) {
    list.push({
      key: 'ask-ai',
      run: () => {
        chat.draft = q
        close()
        router.push('/chat')
      },
    })
  }
  for (const e of entities.value) {
    list.push({
      key: `ent-${e.entity_id}`,
      run: () => {
        close()
        if (e.type === 'University') router.push(`/universities/${e.entity_id}`)
        else if (e.type === 'MajorConcept' || e.type === 'MajorOffering') router.push(`/majors/${e.entity_id}`)
        else router.push({ path: '/graph', query: { id: e.entity_id } })
      },
    })
  }
  for (const r of filteredRoutes.value) {
    list.push({
      key: r.id,
      run: () => {
        close()
        router.push(r.path)
      },
    })
  }
  return list
})

function close() {
  open.value = false
  query.value = ''
  entities.value = []
  activeIndex.value = 0
}

watch(open, (visible) => {
  if (visible) {
    activeIndex.value = 0
    nextTick(() => inputRef.value?.focus())
  }
})

watch(query, (val) => {
  activeIndex.value = 0
  clearTimeout(timer)
  const trimmed = val.trim()
  if (trimmed.length < 2) {
    entities.value = []
    loading.value = false
    return
  }
  timer = setTimeout(async () => {
    const owner = ++gen
    loading.value = true
    try {
      const res = await data<Items<Entity>>('/entities/resolve', { q: trimmed })
      if (owner === gen) entities.value = res.items.slice(0, 6)
    } catch {
      if (owner === gen) entities.value = []
    } finally {
      if (owner === gen) loading.value = false
    }
  }, 220)
})

function onGlobalKey(e: KeyboardEvent) {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    open.value = !open.value
    return
  }
  if (!open.value) return
  if (e.key === 'Escape') {
    e.preventDefault()
    close()
  } else if (e.key === 'ArrowDown') {
    e.preventDefault()
    if (flatItems.value.length) activeIndex.value = (activeIndex.value + 1) % flatItems.value.length
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    if (flatItems.value.length)
      activeIndex.value = (activeIndex.value - 1 + flatItems.value.length) % flatItems.value.length
  } else if (e.key === 'Enter') {
    e.preventDefault()
    flatItems.value[activeIndex.value]?.run()
  }
}

onMounted(() => window.addEventListener('keydown', onGlobalKey))
onBeforeUnmount(() => {
  clearTimeout(timer)
  window.removeEventListener('keydown', onGlobalKey)
})

function itemIndex(key: string): number {
  return flatItems.value.findIndex((i) => i.key === key)
}

function runKey(key: string) {
  flatItems.value.find((i) => i.key === key)?.run()
}

const typeLabel: Record<string, string> = {
  University: '高校',
  MajorConcept: '专业概念',
  MajorOffering: '校内开设',
  Province: '省份',
  City: '城市',
  MainDiscipline: '学科大类',
  SubDiscipline: '二级学科',
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="cmd-backdrop" role="dialog" aria-modal="true" aria-label="全局快速跳转与检索" @click.self="close">
      <div class="cmd-dialog">
        <div class="cmd-input-row">
          <AppIcon name="search" :size="18" />
          <input
            ref="inputRef"
            v-model="query"
            type="text"
            placeholder="搜索高校、专业、功能页，或直接向 AI 助手提问…"
            aria-label="全局搜索"
          />
          <span class="cmd-esc">ESC</span>
        </div>

        <div class="cmd-body">
          <div v-if="query.trim().length >= 2">
            <div class="cmd-group-title">AI 助手直达</div>
            <div class="cmd-list">
              <button
                type="button"
                class="cmd-item"
                :class="{ active: activeIndex === itemIndex('ask-ai') }"
                @mouseenter="activeIndex = itemIndex('ask-ai')"
                @click="runKey('ask-ai')"
              >
                <AppIcon name="sparkles" :size="16" />
                <span>向 Agentic GraphRAG 提问：「{{ query.trim() }}」</span>
                <span class="cmd-item-sub">进入 /chat ↗</span>
              </button>
            </div>
          </div>

          <div v-if="loading || entities.length">
            <div class="cmd-group-title">知识图谱实体匹配 {{ loading ? '（检索中…）' : '' }}</div>
            <div class="cmd-list">
              <button
                v-for="e in entities"
                :key="e.entity_id"
                type="button"
                class="cmd-item"
                :class="{ active: activeIndex === itemIndex(`ent-${e.entity_id}`) }"
                @mouseenter="activeIndex = itemIndex(`ent-${e.entity_id}`)"
                @click="runKey(`ent-${e.entity_id}`)"
              >
                <AppIcon :name="e.type === 'University' ? 'school' : e.type.includes('Major') ? 'major' : 'graph'" :size="16" />
                <span>{{ e.name }}</span>
                <span class="cmd-item-sub">{{ typeLabel[e.type] || e.type }}</span>
              </button>
            </div>
          </div>

          <div v-if="filteredRoutes.length">
            <div class="cmd-group-title">快速导航</div>
            <div class="cmd-list">
              <button
                v-for="r in filteredRoutes"
                :key="r.id"
                type="button"
                class="cmd-item"
                :class="{ active: activeIndex === itemIndex(r.id) }"
                @mouseenter="activeIndex = itemIndex(r.id)"
                @click="runKey(r.id)"
              >
                <AppIcon :name="r.icon" :size="16" />
                <span>{{ r.label }}</span>
                <span class="cmd-item-sub">{{ r.sub }}</span>
              </button>
            </div>
          </div>
        </div>

        <div class="cmd-footer">
          <span>↑↓ 选择 · Enter 确认 · ESC 关闭</span>
          <span>EduGraph 3.0 Quick Jump</span>
        </div>
      </div>
    </div>
  </Teleport>
</template>
