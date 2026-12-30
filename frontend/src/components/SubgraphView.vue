<script setup lang="ts">
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'
import ChartView from './ChartView.vue'
import { entityPath, type SubgraphData, type SubgraphNode } from '../chat'

const props = defineProps<{ subgraph: SubgraphData; compact?: boolean; evidenceNodeIds?: string[]; focusedNodeId?: string }>()
const emit = defineEmits<{ followUp: [node: SubgraphNode] }>()
const activeNode = ref<SubgraphNode>()

const CATEGORY_MAP: Record<string, { index: number; label: string; color: string }> = {
  University: { index: 0, label: '高校', color: '#2455a8' },
  MajorConcept: { index: 1, label: '专业', color: '#c45d3a' },
  MajorOffering: { index: 1, label: '专业', color: '#c45d3a' },
  Discipline: { index: 2, label: '学科', color: '#b57828' },
  MainDiscipline: { index: 2, label: '学科', color: '#b57828' },
  SubDiscipline: { index: 2, label: '学科', color: '#b57828' },
  Province: { index: 3, label: '地区', color: '#786e65' },
  City: { index: 3, label: '地区', color: '#786e65' },
  ScoreRecord: { index: 4, label: '历史录取/分段', color: '#7a5299' },
  MajorScoreRecord: { index: 4, label: '历史录取/分段', color: '#7a5299' },
  FractionalTable: { index: 4, label: '历史录取/分段', color: '#7a5299' },
}

const categories = [
  { name: '高校', itemStyle: { color: '#2455a8' } },
  { name: '专业', itemStyle: { color: '#c45d3a' } },
  { name: '学科', itemStyle: { color: '#b57828' } },
  { name: '地区', itemStyle: { color: '#786e65' } },
  { name: '历史录取/分段', itemStyle: { color: '#7a5299' } },
]

const roleLabels: Record<string, string> = {
  seed: '核心实体',
  shared: '共同节点',
  matched: '推理命中',
  unique: '独有节点',
  context: '关联上下文',
}

const option = computed(() => {
  const evidence = new Set(props.evidenceNodeIds || [])
  const nodes = (props.subgraph?.nodes || []).map((n) => {
    const meta = CATEGORY_MAP[n.type] || CATEGORY_MAP.Discipline
    const size =
      n.role === 'seed' ? 34 : n.role === 'shared' ? 28 : n.role === 'matched' ? 24 : 18
    return {
      id: n.id,
      name: n.name,
      raw: n,
      category: meta.index,
      symbolSize: size,
      itemStyle:
        n.id === props.focusedNodeId
          ? { borderColor: '#c45d3a', borderWidth: 4 }
          : evidence.has(n.id)
            ? { borderColor: '#2455a8', borderWidth: 2.5 }
            : n.role === 'seed'
              ? { borderColor: '#d97757', borderWidth: 3 }
              : n.role === 'shared'
                ? { borderColor: '#2455a8', borderWidth: 2.5 }
                : undefined,
      label: {
        show: n.role === 'seed' || n.role === 'shared' || (props.subgraph?.nodes?.length || 0) <= 22,
        fontSize: n.role === 'seed' ? 12 : 10,
        formatter: (p: { name: string }) => (p.name.length > 10 ? p.name.slice(0, 10) + '…' : p.name),
      },
    }
  })
  const links = (props.subgraph?.edges || []).map((e) => ({
    source: e.source,
    target: e.target,
    value: e.label || e.type,
    lineStyle: {
      width: evidence.has(e.source) && evidence.has(e.target) ? 2.8 : 1.2,
      type: e.type === 'RANK_NEAR' || e.type === 'COMMUNITY_STAT' || e.type.startsWith('COMMON_') ? 'dashed' : 'solid',
      curveness: 0.14,
      opacity: evidence.size && !(evidence.has(e.source) && evidence.has(e.target)) ? 0.42 : 0.78,
    },
    label: {
      show: (props.subgraph?.edges?.length || 0) <= 18,
      formatter: e.label || e.type,
      fontSize: 9,
    },
  }))
  return {
    tooltip: {
      trigger: 'item',
      renderMode: 'richText',
      formatter: (params: any) => {
        if (params.dataType === 'edge') {
          return `关系：${params.data.value}`
        }
        const raw: SubgraphNode | undefined = params.data?.raw
        if (!raw) return params.name
        const role = roleLabels[raw.role] || raw.role
        const ppr = raw.score !== undefined ? `\nPPR 权重：${raw.score}` : ''
        return `${raw.name}\n${raw.type} · ${role}${ppr}`
      },
    },
    legend: {
      bottom: 6,
      itemWidth: 10,
      itemHeight: 10,
      textStyle: { fontSize: 11 },
    },
    series: [
      {
        type: 'graph',
        layout: 'force',
        roam: true,
        draggable: true,
        categories,
        data: nodes,
        links,
        edgeSymbol: ['none', 'arrow'],
        edgeSymbolSize: [4, 7],
        emphasis: { focus: 'adjacency' },
        labelLayout: { hideOverlap: true },
        force: {
          repulsion: props.compact ? 210 : 280,
          edgeLength: [65, 130],
          gravity: 0.1,
        },
      },
    ],
  }
})

function onSelect(data: any) {
  if (data?.raw) activeNode.value = data.raw as SubgraphNode
}

const activeLink = computed(() =>
  activeNode.value ? entityPath({ entity_id: activeNode.value.id, type: activeNode.value.type }) : null,
)
</script>

<template>
  <div v-if="subgraph?.nodes?.length" class="subgraph-panel" :class="{ compact }">
    <div class="subgraph-header">
      <div>
        <strong>本次检索的关系</strong>
        <span>
          {{ subgraph.stats.node_count }} 节点 · {{ subgraph.stats.edge_count }} 关系
          <template v-if="subgraph.stats.ppr_applied"> · PPR 排序</template>
        </span>
      </div>
      <small v-if="evidenceNodeIds?.length">蓝色描边为已引用实体或记录，虚线为查询生成的对照关系</small>
      <small v-else>点击节点查看详情或追问</small>
    </div>
    <div class="subgraph-canvas">
      <ChartView :option="option" @select="onSelect" />
    </div>
    <div v-if="activeNode" class="subgraph-node-bar">
      <span>
        已选：<strong>{{ activeNode.name }}</strong>
        <small>（{{ activeNode.type }} · {{ roleLabels[activeNode.role] || activeNode.role }}）</small>
      </span>
      <div class="subgraph-node-actions">
        <RouterLink v-if="activeLink" :to="activeLink">查看详情 ↗</RouterLink>
        <button
          v-if="['University', 'MajorConcept', 'MajorOffering'].includes(activeNode.type)"
          type="button"
          class="text-button"
          @click="emit('followUp', activeNode)"
        >
          围绕它继续提问
        </button>
      </div>
    </div>
  </div>
</template>
