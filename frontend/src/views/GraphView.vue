<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { data, type Entity, type Graph, type GraphEdge, type Items } from '../api'
import AppIcon from '../components/AppIcon.vue'
import ChartView from '../components/ChartView.vue'
import PageHeading from '../components/PageHeading.vue'

const route = useRoute()
const q = ref('')
const candidates = ref<Entity[]>([])
const nodes = ref<Entity[]>([])
const edges = ref<GraphEdge[]>([])
const selected = ref<Entity>()
const center = ref(String(route.query.id || ''))
const relation = ref('')
const busy = ref(false)
const resolving = ref(false)
const expanded = ref(new Set<string>())
const depths = new Map<string, number>()

const typeMeta: Record<string, { label: string; color: string }> = {
  University: { label: '高校', color: '#2455a8' },
  MajorOffering: { label: '校内开设专业', color: '#c45d3a' },
  MajorConcept: { label: '专业概念', color: '#7a5299' },
  MainDiscipline: { label: '学科大类', color: '#b57828' },
  SubDiscipline: { label: '二级学科', color: '#4c7b9b' },
  Province: { label: '省份', color: '#786e65' },
  City: { label: '城市', color: '#9c8570' },
}

const relationLabels: Record<string, string> = {
  LOCATED_IN: '所在地区',
  BELONGS_TO: '所属分类',
  HAS_DISCIPLINE: '关联学科',
  OFFERS: '开设专业',
  INSTANCE_OF: '对应专业概念',
}

const option = computed(() => ({
  tooltip: {
    trigger: 'item',
    formatter: (p: any) => {
      if (p.dataType === 'edge') return `关系：${relationLabels[p.data.type] || p.data.type}`
      const meta = typeMeta[p.data.type]
      return `${p.data.name}<br/>${meta ? meta.label : p.data.type}`
    },
  },
  series: [
    {
      type: 'graph',
      layout: 'force',
      roam: true,
      draggable: true,
      emphasis: { focus: 'adjacency' },
      label: {
        show: true,
        fontSize: 11,
        formatter: (p: { name: string }) => (p.name.length > 10 ? p.name.slice(0, 10) + '…' : p.name),
      },
      labelLayout: { hideOverlap: true },
      edgeSymbol: ['none', 'arrow'],
      edgeSymbolSize: [4, 7],
      force: { repulsion: 380, edgeLength: [95, 165], gravity: 0.08 },
      data: nodes.value.map((n) => ({
        ...n,
        id: n.entity_id,
        symbolSize: n.entity_id === center.value ? 42 : n.entity_id === selected.value?.entity_id ? 36 : 28,
        itemStyle: {
          color: typeMeta[n.type]?.color || '#6a8077',
          borderColor: n.entity_id === center.value ? '#f59e0b' : '#ffffff',
          borderWidth: n.entity_id === center.value ? 3 : 1.5,
        },
      })),
      links: edges.value.map((e) => ({
        ...e,
        lineStyle: {
          curveness: 0.14,
          width: 1.5,
          opacity: 0.78,
          type: e.provenance === 'derived' ? 'dashed' : 'solid',
        },
        label: {
          show: edges.value.length <= 24,
          fontSize: 10,
          formatter: relationLabels[e.type] || e.type,
        },
      })),
    },
  ],
}))

function chooseNode(id: string) {
  selected.value = nodes.value.find((n) => n.entity_id === id)
}

async function resolve(keyword = q.value) {
  const term = keyword.trim()
  if (!term) return
  q.value = term
  resolving.value = true
  try {
    candidates.value = (await data<Items>('/entities/resolve', { q: term })).items
    if (candidates.value.length) {
      expanded.value.clear()
      await load(candidates.value[0].entity_id)
    }
  } finally {
    resolving.value = false
  }
}

async function load(id: string, append = false) {
  if (append && (depths.get(id) ?? 0) >= 2) return
  if (!append) {
    depths.clear()
    depths.set(id, 0)
  }
  busy.value = true
  try {
    const r = await data<Graph>('/graph/neighbors', { entity_id: id, depth: 1, relation: relation.value })
    const nm = new Map((append ? nodes.value : []).map((n) => [n.entity_id, n]))
    r.nodes.forEach((n) => {
      if (nm.size < 100) {
        nm.set(n.entity_id, n)
        if (!depths.has(n.entity_id)) depths.set(n.entity_id, (depths.get(id) ?? 0) + 1)
      }
    })
    nodes.value = [...nm.values()]
    const em = new Map((append ? edges.value : []).map((e) => [`${e.source}:${e.type}:${e.target}`, e]))
    r.edges.forEach((e) => {
      if (em.size < 150 && nm.has(e.source) && nm.has(e.target)) em.set(`${e.source}:${e.type}:${e.target}`, e)
    })
    edges.value = [...em.values()]
    if (!append) {
      center.value = id
      const root = r.nodes.find((n) => n.entity_id === id)
      selected.value = root
      expanded.value.clear()
      if (root && !candidates.value.some((n) => n.entity_id === id)) candidates.value.push(root)
    }
  } finally {
    busy.value = false
  }
}

function expand() {
  if (!selected.value || expanded.value.size >= 20) return
  expanded.value.add(selected.value.entity_id)
  load(selected.value.entity_id, true)
}

if (center.value) load(center.value)
</script>

<template>
  <section>
    <PageHeading
      title="知识图谱探索工作台"
      kicker="KNOWLEDGE GRAPH STUDIO"
      description="围绕任意高校、专业或学科展开相邻关系，支持逐跳扩展、关系过滤与来源区分（原始边 vs 推导边）。"
      stamp="NEO4J / 278万关系"
    />

    <div class="page-surface">
      <div class="filters">
        <el-input
          v-model="q"
          placeholder="输入高校或专业名，如 北京大学"
          style="width: 240px"
          clearable
          @keyup.enter="resolve()"
        />
        <el-button type="primary" :loading="resolving" @click="resolve()">定位实体</el-button>
        <el-select
          v-model="center"
          placeholder="选择中心实体"
          style="width: 210px"
          @change="expanded.clear(); load(center)"
        >
          <el-option v-for="c in candidates" :key="c.entity_id" :label="`${c.name} · ${typeMeta[c.type]?.label || c.type}`" :value="c.entity_id" />
        </el-select>
        <el-select v-model="relation" placeholder="全部关系类型" clearable @change="center && load(center)">
          <el-option v-for="(label, key) in relationLabels" :key="key" :label="label" :value="key" />
        </el-select>
        <el-button :disabled="!center" @click="expanded.clear(); center && load(center)">重置视角</el-button>
      </div>

      <div class="search-examples" style="padding-top: 12px">
        <span>快速探索：</span>
        <button type="button" @click="resolve('北京大学')">北京大学</button>
        <button type="button" @click="resolve('南京航空航天大学')">南京航空航天大学</button>
        <button type="button" @click="resolve('华南理工大学')">华南理工大学</button>
        <button type="button" @click="resolve('人工智能')">人工智能</button>
      </div>

      <div class="graph-legend">
        <span v-for="(meta, key) in typeMeta" :key="key" class="graph-legend-item">
          <i :style="{ background: meta.color }"></i>
          <span>{{ meta.label }}</span>
        </span>
      </div>
    </div>

    <div class="graph-workspace">
      <div class="page-surface" style="padding: 14px">
        <div v-if="!nodes.length && !busy" class="empty-state" style="border: 0; padding: 80px 20px">
          <span class="empty-state-icon"><AppIcon name="graph" :size="24" /></span>
          <h3>选择一个中心实体开始展开图谱</h3>
          <p>点击上方快速探索标签，或输入任意高校/专业名称定位节点；每次最多展开 20 个邻居，视图上限 100 节点。</p>
        </div>
        <ChartView v-else v-loading="busy" :option="option" style="margin: 0; border: 0; height: 540px" @select="selected = $event" />
      </div>

      <aside class="page-surface graph-inspector">
        <p class="eyebrow"><span class="eyebrow-dot"></span>ENTITY INSPECTOR</p>
        <h2 style="margin: 8px 0 12px">节点检查器</h2>

        <el-select
          v-if="nodes.length"
          :model-value="selected?.entity_id"
          placeholder="快速定位图中节点"
          filterable
          style="width: 100%; margin-bottom: 14px"
          @change="chooseNode"
        >
          <el-option v-for="n in nodes" :key="n.entity_id" :label="n.name" :value="n.entity_id" />
        </el-select>

        <template v-if="selected?.entity_id">
          <div style="padding: 14px; border-radius: 12px; background: var(--bg-subtle); border: 1px solid var(--line)">
            <span class="card-kind">{{ typeMeta[selected.type]?.label || selected.type }}</span>
            <h3 style="margin: 6px 0 4px">{{ selected.name }}</h3>
            <p class="subtle-notice" style="margin: 0">
              当前图谱已载入 {{ nodes.length }} 个节点、{{ edges.length }} 条关系。
            </p>
          </div>

          <div class="graph-inspector-actions">
            <el-button type="primary" :loading="busy" @click="expand">展开相邻节点（+1 跳）</el-button>
            <RouterLink
              v-if="['University', 'MajorConcept', 'MajorOffering'].includes(selected.type)"
              class="ghost-button"
              :to="`/${selected.type === 'University' ? 'universities' : 'majors'}/${selected.entity_id}`"
            >
              <span>查看完整档案详情</span>
              <AppIcon name="arrow-up-right" :size="14" />
            </RouterLink>
            <RouterLink
              v-if="['University', 'MajorConcept', 'MajorOffering'].includes(selected.type)"
              class="ghost-button"
              :to="{ path: '/chat', query: { entity_id: selected.entity_id, type: selected.type, intent: 'profile' } }"
            >
              <AppIcon name="sparkles" :size="14" />
              <span>向 AI 助手提问此实体</span>
            </RouterLink>
          </div>
        </template>
        <p v-else class="subtle-notice">点击左侧图谱中的任意节点，即可查看详情、继续扩展邻居或发起 AI 问答。</p>
      </aside>
    </div>

    <div v-if="edges.length" class="content-panel" style="margin-top: 20px">
      <h2>关系三元组明细（展示前 20 条）</h2>
      <el-table :data="edges.slice(0, 20)">
        <el-table-column label="起点实体" min-width="160">
          <template #default="s">{{ nodes.find((n) => n.entity_id === s.row.source)?.name || s.row.source }}</template>
        </el-table-column>
        <el-table-column label="关系类型" width="150">
          <template #default="s">
            <el-tag size="small" effect="plain">{{ relationLabels[s.row.type] || s.row.type }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="终点实体" min-width="160">
          <template #default="s">{{ nodes.find((n) => n.entity_id === s.row.target)?.name || s.row.target }}</template>
        </el-table-column>
        <el-table-column label="来源口径" width="140">
          <template #default="s">
            <el-tag size="small" :type="s.row.provenance === 'derived' ? 'warning' : 'success'">
              {{ s.row.provenance === 'derived' ? '推导关系' : '原始导入边' }}
            </el-tag>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </section>
</template>
