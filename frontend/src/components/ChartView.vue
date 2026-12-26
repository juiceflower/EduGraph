<script setup lang="ts">
import { onMounted,onBeforeUnmount,ref,watch,shallowRef } from 'vue'
import * as echarts from 'echarts'
import { theme } from '../theme'
const props=defineProps<{option:any}>(),emit=defineEmits<{select:[value:any]}>(),element=ref<HTMLElement>(),chart=shallowRef<echarts.ECharts>()
let observer:ResizeObserver
// ECharts 的主题在初始化时确定，切换明暗时重建实例并保留当前查询数据。
function initialize(){chart.value?.dispose();chart.value=echarts.init(element.value!,theme.value==='dark'?'dark':undefined);chart.value.setOption({...props.option,backgroundColor:'transparent'});chart.value.on('click',p=>emit('select',p.data))}
onMounted(()=>{initialize();observer=new ResizeObserver(()=>chart.value?.resize());observer.observe(element.value!)})
watch(theme,()=>{if(element.value)initialize()})
watch(()=>props.option,v=>chart.value?.setOption({...v,backgroundColor:'transparent'},true),{deep:true})
onBeforeUnmount(()=>{observer?.disconnect();chart.value?.dispose()})
</script>
<template><div ref="element" class="chart"/></template>
