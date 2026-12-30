<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { data, type Items, type Page, type Score, type ScoreCoverage } from '../api'
import ChartView from '../components/ChartView.vue'
import PageHeading from '../components/PageHeading.vue'

type Choice = { entity_id: string; name: string; degree?: string }

const coverage = ref<ScoreCoverage[]>([])
const schools = ref<Choice[]>([])
const offerings = ref<Choice[]>([])
const filters = ref<Record<string, string>>({})
const rows = ref<Score[]>([])
const next = ref<string | null>(null)
const busy = ref(false)
const loading = ref(false)
const error = ref('')
const mode = ref('school')
const offering = ref('')
const route = useRoute()
let generation = 0
let searchGeneration = 0

const fields = [
  ['university_id', '高校', 'university_name'],
  ['province_id', '生源省份', 'province_name'],
  ['category', '考生类别', 'category'],
  ['batch', '批次', 'batch'],
  ['enrollment_type', '招生类型', 'enrollment_type'],
  ['year', '年份', 'year'],
]

function options(field: string) {
  if (field === 'university_id') return schools.value.map((s) => ({ value: s.entity_id, label: s.name }))
  const index = fields.findIndex((x) => x[0] === field)
  const subset = coverage.value.filter((r) =>
    fields.slice(1, index).every(([key]) => !filters.value[key] || String(r[key]) === filters.value[key]),
  )
  return [
    ...new Map(
      subset.map((r) => [String(r[field] ?? ''), { value: String(r[field] ?? ''), label: String(r[fields[index][2]] || '未标注') }]),
    ).values(),
  ]
}

function clearResults() {
  searchGeneration++
  busy.value = false
  rows.value = []
  next.value = null
  error.value = ''
}

async function loadSchools() {
  const owner = ++generation
  loading.value = true
  clearResults()
  filters.value = {}
  offering.value = ''
  coverage.value = []
  offerings.value = []
  schools.value = []
  try {
    const r = await data<Items<Choice>>('/admissions/schools', { major: mode.value === 'major' })
    if (owner === generation) {
      schools.value = r.items
      const id = String(route.query.university_id || '')
      if (id && r.items.some((s) => s.entity_id === id)) {
        filters.value.university_id = id
        await loadConditions()
      }
    }
  } catch {
    if (owner === generation) error.value = '高校列表加载失败，请重试。'
  } finally {
    if (owner === generation) loading.value = false
  }
}

async function loadConditions() {
  const owner = ++generation
  clearResults()
  coverage.value = []
  loading.value = true
  try {
    if (mode.value === 'major' && !offering.value) {
      const r = await data<Items<Choice>>('/admissions/offerings', { university_id: filters.value.university_id })
      if (owner === generation) offerings.value = r.items
      return
    }
    const r = await data<Items<ScoreCoverage>>('/admissions/conditions', {
      university_id: filters.value.university_id,
      offering_id: mode.value === 'major' ? offering.value : undefined,
    })
    if (owner === generation) coverage.value = r.items
  } catch {
    if (owner === generation) error.value = '实际覆盖条件加载失败，请重新选择或重试。'
  } finally {
    if (owner === generation) loading.value = false
  }
}

function changed(field: string) {
  clearResults()
  let reset = false
  for (const [k] of fields) {
    if (reset) delete filters.value[k]
    if (k === field) reset = true
  }
  if (field === 'university_id') {
    offering.value = ''
    offerings.value = []
    coverage.value = []
    if (filters.value.university_id) loadConditions()
    else {
      generation++
      loading.value = false
    }
  }
}

function changeOffering() {
  filters.value = { university_id: filters.value.university_id }
  loadConditions()
}

const ready = computed(
  () => ['university_id', 'province_id', 'category', 'batch'].every((k) => filters.value[k]) && (mode.value === 'school' || !!offering.value),
)

async function search(append = false) {
  if (!ready.value) return
  const owner = ++searchGeneration
  busy.value = true
  error.value = ''
  try {
    const r = await data<Page<Score>>(mode.value === 'major' ? '/admissions/major-scores' : '/scores', {
      ...filters.value,
      offering_id: offering.value || undefined,
      year: filters.value.year || undefined,
      cursor: append ? next.value : undefined,
    })
    if (owner === searchGeneration) {
      rows.value = append ? [...rows.value, ...r.items] : r.items
      next.value = r.next_cursor
    }
  } catch {
    if (owner === searchGeneration) error.value = '查询失败，请重试。'
  } finally {
    if (owner === searchGeneration) busy.value = false
  }
}

const numericScores = computed(() => rows.value.map((r) => r.score).filter((v): v is number => v !== null))
const comparable = computed(
  () =>
    !!filters.value.enrollment_type &&
    !next.value &&
    rows.value.length > 1 &&
    new Set(rows.value.map((r) => r.year)).size === rows.value.length,
)

const chart = computed(() => {
  const sorted = [...rows.value].sort((a, b) => a.year - b.year)
  return {
    tooltip: { trigger: 'axis' },
    grid: { left: 56, right: 24, top: 36, bottom: 44 },
    xAxis: { type: 'category', name: '年份', data: sorted.map((r) => r.year) },
    yAxis: { type: 'value', name: '最低录取分', scale: true },
    series: [
      {
        name: '最低录取分',
        type: 'line',
        smooth: true,
        symbolSize: 8,
        connectNulls: false,
        itemStyle: { color: '#2455a8' },
        lineStyle: { width: 3, color: '#2455a8' },
        areaStyle: { color: 'rgba(36, 85, 168, 0.13)' },
        data: sorted.map((r) => r.score ?? null),
      },
    ],
  }
})

onMounted(async () => {
  if (route.query.mode === 'major') mode.value = 'major'
  await loadSchools()
  if (mode.value === 'major' && offerings.value.some((o) => o.entity_id === route.query.offering_id)) {
    offering.value = String(route.query.offering_id)
    await loadConditions()
  }
  const keys = ['province_id', 'category', 'batch', 'enrollment_type', 'year'] as const
  if (!route.query.province_id || !route.query.category || !route.query.batch) return
  const matching = coverage.value.filter((row) => keys.every((key) => !route.query[key] || String(row[key]) === route.query[key]))
  if (!matching.length) return
  for (const key of keys) if (typeof route.query[key] === 'string') filters.value[key] = String(route.query[key])
  await search()
})
</script>

<template>
  <section>
    <PageHeading
      title="历史录取分数档案"
      kicker="ADMISSION ARCHIVE"
      description="按真实覆盖口径级联筛选，完整保留年份、省份、类别、批次、最低分、位次与原始字段。"
      stamp="132万条历史记录"
    />

    <el-alert
      title="历史快照仅供查询对照，不做当年录取概率预测；缺失分数与位次保持为空，绝不补 0。"
      type="warning"
      :closable="false"
    />

    <div class="page-surface archive-panel">
      <div class="archive-tabs">
        <el-radio-group v-model="mode" @change="loadSchools">
          <el-radio-button value="school">高校录取分</el-radio-button>
          <el-radio-button value="major">专业录取分</el-radio-button>
        </el-radio-group>
        <RouterLink to="/fractional" style="font-size: 13px; font-weight: 550">查看一分一段表 ↗</RouterLink>
      </div>

      <div v-loading="loading" class="filters">
        <el-select
          v-model="filters.university_id"
          placeholder="选择高校"
          aria-label="高校"
          filterable
          clearable
          @change="changed('university_id')"
        >
          <el-option v-for="o in options('university_id')" :key="o.value" :label="o.label" :value="o.value" />
        </el-select>

        <el-select
          v-if="mode === 'major'"
          v-model="offering"
          placeholder="该校专业开设实例"
          aria-label="该校专业实例"
          filterable
          @change="changeOffering"
        >
          <el-option v-for="o in offerings" :key="o.entity_id" :label="o.name + (o.degree ? ' · ' + o.degree : '')" :value="o.entity_id" />
        </el-select>

        <el-select
          v-for="[key, label] in fields.slice(1)"
          :key="key"
          v-model="filters[key]"
          :placeholder="label"
          :aria-label="label"
          :disabled="!coverage.length"
          clearable
          filterable
          @change="changed(key)"
        >
          <el-option v-for="o in options(key)" :key="o.value" :label="o.label" :value="o.value" />
        </el-select>

        <el-button type="primary" :disabled="!ready || loading" :loading="busy" @click="search()">查询分数</el-button>
      </div>

      <p class="subtle-notice" style="margin-top: 12px">
        当前模式覆盖 <strong>{{ schools.length }}</strong> 所高校。请先选高校{{ mode === 'major' ? '和专业实例' : '' }}，再依次选择真实存在的生源省份、类别与批次。
      </p>

      <el-alert v-if="error" :title="error" type="error" :closable="false">
        <el-button size="small" @click="schools.length ? (filters.university_id ? loadConditions() : loadSchools()) : loadSchools()">
          重试加载
        </el-button>
      </el-alert>

      <div v-if="rows.length" class="archive-kpi-row">
        <div class="archive-kpi">
          <span>当前命中记录</span>
          <strong>{{ rows.length }} 条</strong>
        </div>
        <div class="archive-kpi">
          <span>区间最高最低分</span>
          <strong>{{ numericScores.length ? Math.max(...numericScores) + ' 分' : '暂无数值' }}</strong>
        </div>
        <div class="archive-kpi">
          <span>区间最低最低分</span>
          <strong>{{ numericScores.length ? Math.min(...numericScores) + ' 分' : '暂无数值' }}</strong>
        </div>
      </div>

      <el-table max-height="560" v-loading="busy" :data="rows" empty-text="请选择上方覆盖条件后点击查询；没有记录不代表不招生。">
        <el-table-column prop="year" label="年份" width="84" />
        <el-table-column prop="category" label="类别" width="110" />
        <el-table-column prop="batch" label="批次" min-width="130" />
        <el-table-column prop="enrollment_type" label="招生类型" min-width="110" />
        <el-table-column label="最低分" width="96">
          <template #default="s">
            <strong>{{ s.row.score ?? '暂无' }}</strong>
          </template>
        </el-table-column>
        <el-table-column label="最低位次" width="108">
          <template #default="s">{{ s.row.rank?.toLocaleString() ?? '暂无' }}</template>
        </el-table-column>
        <el-table-column prop="low_score_raw" label="原始值" min-width="120" />
        <el-table-column prop="parse_status" label="解析状态" width="100" />
      </el-table>

      <el-button v-if="next" class="load-more" :loading="busy" @click="search(true)">加载更多记录</el-button>

      <ChartView v-if="comparable" :option="chart" style="height: 360px" />
      <p v-else class="subtle-notice">
        趋势图仅在相同招生类型、留空年份、同年记录唯一且分页完整时绘制，绝不跨口径拼接折线。
      </p>
    </div>
  </section>
</template>
