<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ title: string; kicker?: string; description?: string; stamp?: string }>()
const fallbackDesc = computed(
  () =>
    (
      {
        知识图谱探索: '从一个实体出发，沿多跳关系展开高校、专业、学科与地域网络。',
        历史录取分数: '按学校与真实覆盖条件层层筛选，回看同口径历年录取记录。',
        工程状态: '实时检查图谱、关系库、缓存及 Agentic RAG 引擎健康状态。',
      } as Record<string, string>
    )[props.title] || '连接高校、专业与历史档案，让每一次探索有据可循。',
)
</script>

<template>
  <header class="page-heading">
    <div>
      <p class="eyebrow"><span class="eyebrow-dot"></span>{{ kicker || 'EDUGRAPH EXPLORER' }}</p>
      <h1>{{ title }}</h1>
      <p>{{ props.description || fallbackDesc }}</p>
    </div>
    <span class="page-stamp">{{ stamp || 'EDUGRAPH / 3.0' }}</span>
  </header>
</template>
