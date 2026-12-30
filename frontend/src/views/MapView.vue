<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import * as echarts from 'echarts'
import { data, type Items } from '../api'
import AppIcon from '../components/AppIcon.vue'
import ChartView from '../components/ChartView.vue'
import PageHeading from '../components/PageHeading.vue'

type Region = { entity_id: string | null; name: string | null; count: number }

const china = import.meta.glob('../data/china-map.json', { eager: true, import: 'default' })['../data/china-map.json']
if (china) echarts.registerMap('edugraph-china', china as Parameters<typeof echarts.registerMap>[1])

const provinces = ref<Region[]>([])
const cities = ref<Region[]>([])
const selected = ref('')
const busy = ref(false)
const error = ref('')
const cityError = ref('')
let generation = 0

const current = computed(() => provinces.value.find((p) => p.entity_id === selected.value))
const total = computed(() => provinces.value.reduce((sum, p) => sum + p.count, 0))
const maxCityCount = computed(() => Math.max(1, ...cities.value.map((c) => c.count)))

const option = computed(() => ({
  tooltip: {
    trigger: 'item',
    formatter: (p: any) => `<b>${p.name}</b><br/>目录高校：${p.data?.value ?? '暂无'} 所`,
  },
  visualMap: {
    min: 0,
    max: Math.max(1, ...provinces.value.map((p) => p.count)),
    left: 14,
    bottom: 16,
    text: ['高校密集', '高校较少'],
    inRange: { color: ['#eaf1fc', '#84aee6', '#2455a8'] },
  },
  series: [
    {
      type: 'map',
      map: 'edugraph-china',
      roam: true,
      scaleLimit: { min: 0.85, max: 6 },
      layoutCenter: ['50%', '48%'],
      layoutSize: '104%',
      selectedMode: 'single',
      label: { show: false },
      itemStyle: { borderColor: '#b9c9df', borderWidth: 0.7 },
      emphasis: { label: { show: true }, itemStyle: { areaColor: '#d97757' } },
      select: { itemStyle: { areaColor: '#c45d3a' } },
      data: provinces.value
        .filter((p) => p.name)
        .map((p) => ({ name: p.name, value: p.count, entity_id: p.entity_id })),
    },
  ],
}))

async function load() {
  busy.value = true
  error.value = ''
  try {
    provinces.value = (await data<Items<Region>>('/geography/provinces')).items
  } catch {
    error.value = '地图统计加载失败，请重试。'
  } finally {
    busy.value = false
  }
}

async function choose(value?: any) {
  const id = typeof value === 'string' ? value : value?.entity_id
  if (!id) return
  selected.value = id
  cities.value = []
  cityError.value = ''
  const owner = ++generation
  try {
    const r = await data<Items<Region>>('/geography/cities', { province_id: id })
    if (owner === generation) cities.value = r.items
  } catch {
    if (owner === generation) cityError.value = '城市分布加载失败，请重新选择省份。'
  }
}

onMounted(load)
</script>

<template>
  <section>
    <PageHeading
      title="全国高校地理图谱"
      kicker="UNIVERSITY ATLAS"
      description="从全国省份到城市分布，直观洞察高校资源格局并一键穿透至目标省市高校目录。"
      stamp="GEOGRAPHY / ATLAS"
    />

    <div class="atlas-summary">
      <strong>{{ total.toLocaleString() }}</strong>
      <span>所高校 · 来自当前完整历史目录</span>
      <span>{{ china ? '点击地图任意省份或从右侧切换，探索城市高校占比' : '从右侧选择省份，探索城市与高校分布' }}</span>
    </div>

    <el-alert v-if="error" :title="error" type="error" :closable="false">
      <el-button size="small" @click="load">重试</el-button>
    </el-alert>

    <div class="map-layout">
      <div v-loading="busy" class="page-surface map-surface">
        <template v-if="china">
          <ChartView :option="option" @select="choose" />
          <p class="subtle-notice" style="margin: 0">
            支持鼠标滚轮缩放与拖动查看；统计数据反映历史图谱完整目录。
          </p>
        </template>
        <p v-else class="subtle-notice">当前未配置本地地图边界，请通过右侧省份列表查看城市分布。</p>
      </div>

      <aside class="page-surface map-details">
        <p class="eyebrow"><span class="eyebrow-dot"></span>EXPLORE BY REGION</p>
        <h2 style="margin: 8px 0 14px">{{ current?.name || '选择一个省份探索' }}</h2>

        <el-select v-model="selected" placeholder="选择省份" aria-label="地图省份" filterable style="width: 100%" @change="choose">
          <el-option
            v-for="p in provinces.filter((p) => p.entity_id)"
            :key="p.entity_id!"
            :label="`${p.name} · ${p.count} 所`"
            :value="p.entity_id!"
          />
        </el-select>

        <template v-if="current">
          <p class="map-count">
            {{ current.count }} <small>所高校</small>
          </p>
          <RouterLink class="primary-button map-link" :to="{ path: '/universities', query: { province_id: selected } }">
            <span>浏览{{ current.name }}全部高校</span>
            <AppIcon name="arrow-up-right" :size="15" />
          </RouterLink>

          <h3 style="margin: 0 0 10px; font-size: 14px">城市分布占比</h3>
          <p v-if="cityError" role="alert" class="form-error">{{ cityError }}</p>
          <div class="city-list">
            <RouterLink
              v-for="c in cities"
              :key="c.entity_id || 'unknown'"
              class="city-item"
              :to="{ path: '/universities', query: { province_id: selected, ...(c.entity_id ? { city_id: c.entity_id } : {}) } }"
            >
              <span>{{ c.name || '城市未标注' }}</span>
              <b>{{ c.count }} 所 ↗</b>
              <span class="city-bar"><i :style="{ width: Math.max(8, Math.round((c.count / maxCityCount) * 100)) + '%' }"></i></span>
            </RouterLink>
          </div>
        </template>
        <p v-else class="subtle-notice" style="margin-top: 14px">
          点击地图或从下拉框选择省份后，将在此显示该省高校总数与各城市高校数量占比。
        </p>
      </aside>
    </div>
  </section>
</template>
