<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, data, type Entity, type Page, type Regions } from '../api'
import AppIcon from '../components/AppIcon.vue'
import EntityCard from '../components/EntityCard.vue'
import PageHeading from '../components/PageHeading.vue'
import { useAuthStore } from '../stores/auth'

const props = defineProps<{ kind: 'universities' | 'majors' }>()
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const items = ref<Entity[]>([])
const options = ref<Regions>({ regions: [], honors: [] })
const next = ref<string | null>(null)
const busy = ref(false)
const query = ref<Record<string, string>>({})
const error = ref('')
const total = ref<number | null>(null)
const previous = ref<string[]>([])
const reload = ref(0)

const isSchool = computed(() => props.kind === 'universities')
const provinces = computed(() => options.value.regions.filter((x) => x.type === 'Province'))
const cities = computed(() =>
  options.value.regions.filter(
    (x) => x.type === 'City' && (!query.value.province_id || x.province_id === query.value.province_id),
  ),
)
const disciplines = computed(() => options.value.regions.filter((x) => x.type.includes('Discipline')))
const activeFilters = computed(() =>
  Object.entries(query.value)
    .filter(([k, v]) => v && k !== 'cursor')
    .map(([key, value]) => ({
      key,
      value,
      label:
        options.value.regions.find((e) => e.entity_id === value)?.name ||
        ({ MajorConcept: '专业概念', MajorOffering: '校内开设实例' } as Record<string, string>)[value] ||
        (key === 'university_id' ? '指定高校' : key === 'major_id' ? '指定专业' : value),
    })),
)

let controller: AbortController | undefined
let timer: ReturnType<typeof setTimeout> | undefined

watch(
  () => [props.kind, route.query, reload.value],
  async () => {
    query.value = Object.fromEntries(Object.entries(route.query).map(([k, v]) => [k, String(v || '')]))
    controller?.abort()
    const current = new AbortController()
    controller = current
    busy.value = true
    error.value = ''
    try {
      const r = await data<Page>(
        '/' + props.kind,
        { ...Object.fromEntries(Object.entries(query.value).filter(([, v]) => v !== '')), limit: 12 },
        current.signal,
      )
      if (current !== controller) return
      items.value = r.items
      next.value = r.next_cursor
      total.value = r.total_count ?? null
    } catch (e: any) {
      if (e.code !== 'ERR_CANCELED' && current === controller) {
        error.value = '暂时无法获取目录，请检查服务连接后重试'
        items.value = []
      }
    } finally {
      if (current === controller) busy.value = false
    }
  },
  { immediate: true, deep: true },
)

data<Regions>('/regions')
  .then((r) => (options.value = r))
  .catch(() => {})

async function search(record = true) {
  clearTimeout(timer)
  previous.value = []
  const before = route.fullPath
  await router.push({
    path: '/' + props.kind,
    query: { ...query.value, q: query.value.q?.trim() || undefined, cursor: undefined },
  })
  if (route.fullPath === before) reload.value++
  if (record && auth.user) {
    await api.post('/search-history', {
      query_text: query.value.q || '',
      route: props.kind,
      filters: Object.fromEntries(Object.entries(query.value).filter(([k]) => k !== 'cursor')),
    })
  }
}

function debounce() {
  clearTimeout(timer)
  timer = setTimeout(() => {
    if (router.currentRoute.value.path === '/' + props.kind) search(false)
  }, 420)
}

function reset() {
  query.value = {}
  search(false)
}

function remove(key: string) {
  delete query.value[key]
  if (key === 'province_id') delete query.value.city_id
  search(false)
}

function forward() {
  previous.value.push(String(route.query.cursor || ''))
  router.push({ query: { ...route.query, cursor: next.value || undefined } })
}

function back() {
  router.push({ query: { ...route.query, cursor: previous.value.pop() || undefined } })
}

onBeforeUnmount(() => {
  controller?.abort()
  clearTimeout(timer)
})
</script>

<template>
  <section class="catalog-page">
    <PageHeading
      :title="isSchool ? '与理想大学，不期而遇' : '把兴趣，变成你的方向'"
      :kicker="isSchool ? 'UNIVERSITY EXPLORER' : 'MAJOR EXPLORER'"
      :description="
        isSchool
          ? '按地域与 985 / 211 / 双一流属性组合筛选，深入查看学校简介、专业开设与历史录取。'
          : '按专业名称、学科门类、培养层次与学制检索，区分通用专业概念与校内实际开设实例。'
      "
      :stamp="isSchool ? '高校目录 / 01' : '专业目录 / 02'"
    />

    <div class="catalog-search-panel">
      <el-form @submit.prevent="search()">
        <div class="keyword-row">
          <AppIcon name="search" :size="18" />
          <el-input
            v-model="query.q"
            aria-label="名称搜索"
            :placeholder="
              isSchool ? '搜索学校全称或关键词，例如 浙江大学、南京航空航天大学' : '搜索专业名称，例如 临床医学、智能车辆'
            "
            clearable
            @input="debounce"
          />
          <el-button aria-label="搜索" type="primary" native-type="submit" size="large">搜索 ↗</el-button>
        </div>

        <div class="filters">
          <span class="filter-label">组合筛选</span>
          <template v-if="isSchool">
            <el-select
              v-model="query.province_id"
              aria-label="省份"
              placeholder="全部省份"
              clearable
              filterable
              @change="delete query.city_id; search(false)"
            >
              <el-option v-for="p in provinces" :key="p.entity_id" :label="p.name" :value="p.entity_id" />
            </el-select>
            <el-select v-model="query.city_id" placeholder="全部城市" clearable filterable @change="search(false)">
              <el-option v-for="p in cities" :key="p.entity_id" :label="p.name" :value="p.entity_id" />
            </el-select>
            <el-select v-model="query.honor" placeholder="全部院校属性" clearable @change="search(false)">
              <el-option v-for="h in options.honors" :key="h" :value="h" />
            </el-select>
          </template>
          <template v-else>
            <el-select v-model="query.kind" placeholder="专业概念 / 开设实例" clearable @change="search(false)">
              <el-option label="专业概念" value="MajorConcept" />
              <el-option label="校内开设实例" value="MajorOffering" />
            </el-select>
            <el-select v-model="query.discipline" placeholder="全部学科分类" clearable filterable @change="search(false)">
              <el-option v-for="d in disciplines" :key="d.entity_id" :label="d.name" :value="d.entity_id" />
            </el-select>
            <el-input v-model="query.degree" placeholder="培养层次，如 本科" @keyup.enter="search()" />
            <el-input v-model="query.duration" placeholder="学制，如 四年" @keyup.enter="search()" />
          </template>
          <el-button text @click="reset">重置全部</el-button>
        </div>
      </el-form>

      <div v-if="activeFilters.length" class="active-filters">
        <span>已选条件：</span>
        <el-tag v-for="f in activeFilters" :key="f.key" closable @close="remove(f.key)">{{ f.label }}</el-tag>
      </div>
    </div>

    <div class="coverage-note">
      <AppIcon name="database" :size="15" />
      <p>
        {{
          isSchool
            ? '高校基础目录已完整导入；各校简介和专业关联的覆盖完整度因原始快照而异。'
            : '专业目录按历史图谱分批导入；概念与校内开设实例分别保留，未查到不代表学校未开设。'
        }}
      </p>
      <RouterLink to="/status">服务状态 ↗</RouterLink>
    </div>

    <div class="results-heading">
      <h2>
        {{ query.q ? '搜索结果' : isSchool ? '高校一览' : '专业一览' }}
        <span v-if="total !== null">{{ total.toLocaleString() }} <small>条匹配</small></span>
      </h2>
      <span>按名称排序 · 每页 12 条</span>
    </div>

    <div v-if="error" class="empty-state">
      <span class="empty-state-icon"><AppIcon name="activity" :size="22" /></span>
      <h3>连接暂时遇到问题</h3>
      <p>{{ error }}</p>
      <el-button type="primary" @click="search(false)">重新加载</el-button>
    </div>

    <div v-else-if="busy" class="card-grid skeleton-grid">
      <el-skeleton v-for="i in 6" :key="i" animated :rows="4" />
    </div>

    <div v-else-if="!items.length" class="empty-state">
      <span class="empty-state-icon"><AppIcon name="search" :size="22" /></span>
      <h3>暂时没有找到匹配结果</h3>
      <p>
        可以缩短关键词，或放宽地区、属性、学制条件后再试。
        {{ !isSchool ? '如果仍未找到，也可以前往 AI 知识助手使用语义泛化找专业。' : '' }}
      </p>
      <div style="display: flex; gap: 10px; justify-content: center; flex-wrap: wrap">
        <el-button type="primary" @click="reset">清除条件，浏览全部</el-button>
        <RouterLink to="/chat" class="ghost-button">试试 AI 语义泛化找专业 ✧</RouterLink>
      </div>
    </div>

    <div v-else class="card-grid">
      <EntityCard v-for="item in items" :key="item.entity_id" :item="item" />
    </div>

    <div class="pagination">
      <span>{{ items.length ? '当前页展示 ' + items.length + ' 条档案记录' : '没有匹配资料' }}</span>
      <div>
        <el-button :disabled="!route.query.cursor" @click="search(false)">回到首页</el-button>
        <el-button :disabled="!previous.length || busy" @click="back">上一页</el-button>
        <el-button :disabled="!next || busy" aria-label="下一页" @click="forward">下一页 →</el-button>
      </div>
    </div>
  </section>
</template>
