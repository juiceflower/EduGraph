<script setup lang="ts">
import { computed } from 'vue'
const props=defineProps<{title:string;kicker?:string;description?:string}>()
const description=computed(()=>({'知识图谱探索':'从一个实体出发，沿着关系发现更多联系。','历史录取分数':'筛选实际覆盖条件，回看同一口径下的历年变化。','工程状态':'服务是否正常，在这里一目了然。'} as Record<string,string>)[props.title]||'连接信息，探索教育知识。')
</script>
<template><div class="page-heading"><div><p class="eyebrow">{{kicker||'EDUGRAPH EXPLORER'}}</p><h1>{{title}}</h1><p>{{props.description||description}}</p></div><span class="page-stamp">EDUGRAPH / EXPLORE</span></div></template>
