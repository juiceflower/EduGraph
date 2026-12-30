<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { data, type Items } from '../api'
import ChartView from '../components/ChartView.vue'
import PageHeading from '../components/PageHeading.vue'

type Coverage = {
  table_id: string
  province_id: string
  province_name: string
  year: number
  category: string
  degree: string
  row_count: number
}
type Band = {
  score_label: string
  count: number | null
  cumulative: number | null
  rank_range: string | null
  batch: string | null
  raw: Record<string, unknown>
}
type Result = { items: Band[]; table: Record<string, unknown>; total_count: number; next_offset: number | null }

const coverage = ref<Coverage[]>([])
const filters = ref<Record<string, string>>({})
const score = ref<number>()
const result = ref<Result>()
const busy = ref(false)
const error = ref('')
const offset = ref(0)
const fields = [
  ['province_id', '生源省份', 'province_name'],
  ['year', '年份', 'year'],
  ['category', '考生类别', 'category'],
  ['degree', '层次', 'degree'],
]
let generation = 0
const route = useRoute()

function options(key: string) {
  const index = fields.findIndex((f) => f[0] === key)
  const subset = coverage.value.filter((r) =>
    fields.slice(0, index).every(([k]) => !filters.value[k] || String(r[k as keyof Coverage]) === filters.value[k]),
  )
  return [
    ...new Map(
      subset.map((r) => [
        String(r[key as keyof Coverage]),
        { value: String(r[key as keyof Coverage]), label: String(r[fields[index][2] as keyof Coverage] || '未标注') },
      ]),
    ).values(),
  ]
}

const selected = computed(() =>
  coverage.value.find((r) => fields.every(([k]) => String(r[k as keyof Coverage]) === filters.value[k])),
)

function invalidateScore() {
  generation++
  busy.value = false
  result.value = undefined
  error.value = ''
}

function changed(key: string) {
  generation++
  busy.value = false
  result.value = undefined
  error.value = ''
  let reset = false
  for (const [k] of fields) {
    if (reset) delete filters.value[k]
    if (k === key) reset = true
  }
}

async function load() {
  busy.value = true
  error.value = ''
  try {
    coverage.value = (await data<Items<Coverage>>('/fractional/coverage')).items
  } catch {
    error.value = '覆盖范围加载失败，请重试。'
  } finally {
    busy.value = false
  }
}

async function search(page = 0) {
  if (!selected.value) return
  const owner = ++generation
  busy.value = true
  error.value = ''
  try {
    const r = await data<Result>('/fractional/tables/' + selected.value.table_id, { score: score.value, offset: page })
    if (owner === generation) {
      result.value = r
      offset.value = page
    }
  } catch {
    if (owner === generation) error.value = '查询失败，请重试。'
  } finally {
    if (owner === generation) busy.value = false
  }
}

const chart = computed(() => ({
  tooltip: { trigger: 'axis' },
  grid: { left: 62, right: 24, top: 32, bottom: 68 },
  xAxis: { type: 'category', name: '分数段', data: result.value?.items.map((r) => r.score_label) },
  yAxis: { type: 'value', name: '本段人数' },
  series: [
    {
      name: '本段人数',
      type: 'bar',
      data: result.value?.items.map((r) => r.count),
      itemStyle: { color: '#3568bd', borderRadius: [5, 5, 0, 0] },
    },
  ],
}))

onMounted(async () => {
  await load()
  const table = coverage.value.find((row) => row.table_id === route.query.table_id)
  if (!table) return
  filters.value = {
    province_id: table.province_id,
    year: String(table.year),
    category: table.category,
    degree: table.degree,
  }
  const value = Number(route.query.score)
  if (typeof route.query.score === 'string' && route.query.score.trim() && Number.isFinite(value) && value >= 0 && value <= 1000) {
    score.value = value
  }
  await search()
})
</script>

<template>
  <section>
    <PageHeading
      title="一分一段历史原表"
      kicker="SCORE DISTRIBUTION"
      description="在真实历史分段表中核对分数段、本段人数、累计人数与原始位次区间，支持展开查看原始 JSON 字段。"
      stamp="449 份历史原表"
    />

    <el-alert
      title="历史数据仅覆盖 2016–2023 年的部分省份、类别与层次组合，请以级联下拉实际覆盖为准；不据此推算当前录取概率。"
      type="warning"
      :closable="false"
    />

    <div class="page-surface archive-panel">
      <div class="archive-tabs">
        <span>已导入 <strong>{{ coverage.length }}</strong> 份历史分布表</span>
        <RouterLink to="/scores" style="font-size: 13px; font-weight: 550">查看历史录取分数 ↗</RouterLink>
      </div>

      <div class="filters">
        <el-select
          v-for="[key, label] in fields"
          :key="key"
          v-model="filters[key]"
          :placeholder="label"
          :aria-label="label"
          filterable
          clearable
          @change="changed(key)"
        >
          <el-option v-for="o in options(key)" :key="o.value" :label="o.label" :value="o.value" />
        </el-select>

        <el-input-number
          v-model="score"
          :min="0"
          :max="1000"
          :step="0.1"
          :controls="false"
          placeholder="分数（可留空查整表）"
          aria-label="分数筛选"
          @change="invalidateScore"
        />

        <el-button type="primary" :disabled="!selected" :loading="busy" @click="search()">查询分布</el-button>
      </div>

      <p class="subtle-notice" style="margin-top: 12px">
        留空分数可浏览完整分段表，或输入具体分数精确定位原表区间；未知分段不作插值，缺失人数不填 0。
      </p>

      <el-alert v-if="error" :title="error" type="error" :closable="false">
        <el-button size="small" @click="coverage.length ? search() : load()">重试</el-button>
      </el-alert>

      <div v-if="result && result.items.length" class="archive-kpi-row">
        <div class="archive-kpi">
          <span>匹配分段数</span>
          <strong>{{ result.total_count }} 个</strong>
        </div>
        <div class="archive-kpi">
          <span>首条分段</span>
          <strong>{{ result.items[0].score_label }} 分</strong>
        </div>
        <div class="archive-kpi">
          <span>首条累计位次</span>
          <strong>{{ result.items[0].cumulative?.toLocaleString() ?? '未标注' }}</strong>
        </div>
      </div>

      <el-table max-height="560" v-loading="busy" :data="result?.items || []" empty-text="请选择上方实际覆盖条件后查询。">
        <el-table-column prop="score_label" label="分数段" width="120" />
        <el-table-column label="本段人数" width="120">
          <template #default="s">{{ s.row.count?.toLocaleString() ?? '未标注' }}</template>
        </el-table-column>
        <el-table-column label="累计人数" width="130">
          <template #default="s">
            <strong>{{ s.row.cumulative?.toLocaleString() ?? '未标注' }}</strong>
          </template>
        </el-table-column>
        <el-table-column prop="rank_range" label="位次区间" min-width="150" />
        <el-table-column prop="batch" label="批次" min-width="110" />
        <el-table-column type="expand" label="原字段" width="80">
          <template #default="s">
            <pre class="raw-evidence">{{ JSON.stringify(s.row.raw, null, 2) }}</pre>
          </template>
        </el-table-column>
      </el-table>

      <div v-if="result" class="pagination">
        <span>匹配 {{ result.total_count }} 个分段 · 当前展示 {{ result.items.length ? offset + 1 : 0 }}–{{ offset + result.items.length }}</span>
        <div>
          <el-button :disabled="offset === 0 || busy" @click="search(Math.max(0, offset - 50))">上一页</el-button>
          <el-button :disabled="result.next_offset === null || busy" @click="search(result.next_offset!)">下一页</el-button>
        </div>
      </div>

      <ChartView v-if="result && result.items.length > 1" :option="chart" style="height: 360px" />
      <p v-if="result" class="subtle-notice">
        图表展示当前页本段人数分布。证据溯源标识：{{ result.table.source_record_id }}；点击每行左侧箭头可展开原始字段。
      </p>
    </div>
  </section>
</template>
