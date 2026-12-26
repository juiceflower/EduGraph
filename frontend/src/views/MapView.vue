<script setup lang="ts">
import { computed,ref,onMounted } from 'vue'
import * as echarts from 'echarts'
import { data,type Items } from '../api'
import ChartView from '../components/ChartView.vue'
import PageHeading from '../components/PageHeading.vue'
type Region={entity_id:string|null;name:string|null;count:number}
// 本地地图边界可选。未提供时仍可按省份查看城市与高校分布。
const china = import.meta.glob('../data/china-map.json', { eager: true, import: 'default' })['../data/china-map.json']
if (china) echarts.registerMap('edugraph-china', china as Parameters<typeof echarts.registerMap>[1])
const provinces=ref<Region[]>([]),cities=ref<Region[]>([]),selected=ref(''),busy=ref(false),error=ref(''),cityError=ref('')
let generation=0
const current=computed(()=>provinces.value.find(p=>p.entity_id===selected.value))
const total=computed(()=>provinces.value.reduce((sum,p)=>sum+p.count,0))
const option=computed(()=>({tooltip:{trigger:'item',formatter:(p:any)=>`${p.name}：${p.data?.value??'暂无'} 所高校`},visualMap:{min:0,max:Math.max(1,...provinces.value.map(p=>p.count)),left:12,bottom:15,text:['高校较多','高校较少'],inRange:{color:['#dcece2','#7fb8a0','#236c56']}},series:[{type:'map',map:'edugraph-china',roam:true,scaleLimit:{min:.8,max:6},layoutCenter:['50%','47%'],layoutSize:'105%',selectedMode:'single',label:{show:false},itemStyle:{borderColor:'#abc4b6',borderWidth:.6},emphasis:{label:{show:true},itemStyle:{areaColor:'#e4bc7c'}},select:{itemStyle:{areaColor:'#e4bc7c'}},data:provinces.value.filter(p=>p.name).map(p=>({name:p.name,value:p.count,entity_id:p.entity_id}))}]}))
async function load(){busy.value=true;error.value='';try{provinces.value=(await data<Items<Region>>('/geography/provinces')).items}catch{error.value='地图统计加载失败，请重试。'}finally{busy.value=false}}
async function choose(value?:any){
  // 点击地图和下拉选择共用同一个标识；连续切换省份时只接受最后一次返回。
  const id=typeof value==='string'?value:value?.entity_id;if(!id)return
  selected.value=id;cities.value=[];cityError.value='';const owner=++generation
  try{const r=await data<Items<Region>>('/geography/cities',{province_id:id});if(owner===generation)cities.value=r.items}catch{if(owner===generation)cityError.value='城市分布加载失败，请重新选择省份。'}
}
onMounted(load)
</script>
<template><section><PageHeading title="高校地图" kicker="UNIVERSITY ATLAS" description="从地理出发，发现高校分布与城市里的学习机会。"/><div class="atlas-summary"><strong>{{total.toLocaleString()}}</strong><span>所高校 · 来自当前完整目录</span><span>{{china ? '点击地图或选择省份，继续探索城市与高校' : '选择省份，继续探索城市与高校'}}</span></div><el-alert v-if="error" :title="error" type="error" :closable="false"><el-button @click="load">重试</el-button></el-alert><div class="map-layout"><div class="page-surface map-surface" v-loading="busy"><template v-if="china"><ChartView :option="option" @select="choose"/><p class="subtle-notice">支持滚轮缩放与拖动。统计反映历史图谱目录，不代表最新院校数量。</p></template><p v-else class="subtle-notice">当前未配置地图边界，可通过省份下拉框查看城市与高校分布。</p></div><aside class="page-surface map-details"><p class="eyebrow">EXPLORE BY REGION</p><h2>{{current?.name||'选择一片新的方向'}}</h2><el-select v-model="selected" placeholder="选择省份" aria-label="地图省份" filterable @change="choose"><el-option v-for="p in provinces.filter(p=>p.entity_id)" :key="p.entity_id!" :label="`${p.name} · ${p.count} 所`" :value="p.entity_id!"/></el-select><template v-if="current"><p class="map-count">{{current.count}} <small>所高校</small></p><RouterLink class="primary-button map-link" :to="{path:'/universities',query:{province_id:selected}}">浏览该省高校 ↗</RouterLink><h3>城市分布</h3><p v-if="cityError" role="alert">{{cityError}}</p><div class="city-list"><RouterLink v-for="c in cities" :key="c.entity_id||'unknown'" :to="{path:'/universities',query:{province_id:selected,...(c.entity_id?{city_id:c.entity_id}:{})}}"><span>{{c.name||'城市未标注'}}</span><b>{{c.count}} <small>所 ↗</small></b></RouterLink></div></template><p v-else class="subtle-notice">选择省份后，可查看当前目录中的高校数量及城市分布。</p></aside></div></section></template>
