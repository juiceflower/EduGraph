<script setup lang="ts">
import PageHeading from '../components/PageHeading.vue'
import { computed,ref,onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { data,type ScoreCoverage,type Score,type Items,type Page } from '../api'
import ChartView from '../components/ChartView.vue'
type Choice={entity_id:string;name:string;degree?:string}
const coverage=ref<ScoreCoverage[]>([]),schools=ref<Choice[]>([]),offerings=ref<Choice[]>([])
const filters=ref<Record<string,string>>({}),rows=ref<Score[]>([]),next=ref<string|null>(null)
const busy=ref(false),loading=ref(false),error=ref(''),mode=ref('school'),offering=ref('')
const route=useRoute()
let generation=0,searchGeneration=0
// 高校/专业决定元数据范围，后续选项只来自已验证的真实条件组合。
const fields=[['university_id','高校','university_name'],['province_id','省份','province_name'],['category','类别','category'],['batch','批次','batch'],['enrollment_type','招生类型','enrollment_type'],['year','年份','year']]
function options(field:string){
  if(field==='university_id')return schools.value.map(s=>({value:s.entity_id,label:s.name}))
  const index=fields.findIndex(x=>x[0]===field)
  const subset=coverage.value.filter(r=>fields.slice(1,index).every(([key])=>!filters.value[key]||String(r[key])===filters.value[key]))
  return [...new Map(subset.map(r=>[String(r[field]??''),{value:String(r[field]??''),label:String(r[fields[index][2]]||'未标注')}])).values()]
}
function clearResults(){searchGeneration++;busy.value=false;rows.value=[];next.value=null;error.value=''}
async function loadSchools(){
  const owner=++generation;loading.value=true;clearResults();filters.value={};offering.value='';coverage.value=[];offerings.value=[];schools.value=[]
  try{const r=await data<Items<Choice>>('/admissions/schools',{major:mode.value==='major'});if(owner===generation){schools.value=r.items;const id=String(route.query.university_id||'');if(id&&r.items.some(s=>s.entity_id===id)){filters.value.university_id=id;await loadConditions()}}}
  catch{if(owner===generation)error.value='高校列表加载失败，请重试。'}finally{if(owner===generation)loading.value=false}
}
async function loadConditions(){
  // 请求序号隔离快速切换高校时的旧返回；目录不再使用全库截断的覆盖预览。
  const owner=++generation;clearResults();coverage.value=[];loading.value=true
  try{
    if(mode.value==='major'&&!offering.value){const r=await data<Items<Choice>>('/admissions/offerings',{university_id:filters.value.university_id});if(owner===generation)offerings.value=r.items;return}
    const r=await data<Items<ScoreCoverage>>('/admissions/conditions',{university_id:filters.value.university_id,offering_id:mode.value==='major'?offering.value:undefined})
    if(owner===generation)coverage.value=r.items
  }catch{if(owner===generation)error.value='实际覆盖条件加载失败，请重新选择或重试。'}finally{if(owner===generation)loading.value=false}
}
function changed(field:string){
  clearResults();let reset=false
  for(const [k] of fields){if(reset)delete filters.value[k];if(k===field)reset=true}
  if(field==='university_id'){offering.value='';offerings.value=[];coverage.value=[];if(filters.value.university_id)loadConditions();else{generation++;loading.value=false}}
}
function changeOffering(){filters.value={university_id:filters.value.university_id};loadConditions()}
const ready=computed(()=>['university_id','province_id','category','batch'].every(k=>filters.value[k])&&(mode.value==='school'||!!offering.value))
async function search(append=false){
  if(!ready.value)return
  const owner=++searchGeneration;busy.value=true;error.value=''
  try{const r=await data<Page<Score>>(mode.value==='major'?'/admissions/major-scores':'/scores',{...filters.value,offering_id:offering.value||undefined,year:filters.value.year||undefined,cursor:append?next.value:undefined});if(owner===searchGeneration){rows.value=append?[...rows.value,...r.items]:r.items;next.value=r.next_cursor}}
  catch{if(owner===searchGeneration)error.value='查询失败，请重试。'}finally{if(owner===searchGeneration)busy.value=false}
}
// 招生类型一致、同年唯一且分页完整时才画趋势，不能跨条件拼接曲线。
const comparable=computed(()=>!!filters.value.enrollment_type&&!next.value&&rows.value.length>1&&new Set(rows.value.map(r=>r.year)).size===rows.value.length)
const chart=computed(()=>{const sorted=[...rows.value].sort((a,b)=>a.year-b.year);return {xAxis:{type:'category',name:'历史年份',data:sorted.map(r=>r.year)},yAxis:{type:'value',name:'最低录取分数'},tooltip:{trigger:'axis'},series:[{type:'line',connectNulls:false,data:sorted.map(r=>r.score??null)}]}})
onMounted(async()=>{
  if(route.query.mode==='major')mode.value='major'
  await loadSchools()
  if(mode.value==='major'&&offerings.value.some(o=>o.entity_id===route.query.offering_id)){
    offering.value=String(route.query.offering_id)
    await loadConditions()
  }
  // 只从同一份覆盖记录预填链接条件，避免逐字段碰巧各自存在却不能组成真实口径。
  const keys=['province_id','category','batch','enrollment_type','year'] as const
  if(!route.query.province_id||!route.query.category||!route.query.batch)return
  const matching=coverage.value.filter(row=>keys.every(key=>!route.query[key]||String(row[key])===route.query[key]))
  if(!matching.length)return
  for(const key of keys)if(typeof route.query[key]==='string')filters.value[key]=String(route.query[key])
  await search()
})
</script>
<template><section><PageHeading title="历史录取分数" kicker="ADMISSION ARCHIVE" description="回到真实的招生记录，理解每一条分数的条件。"/><el-alert title="历史资料，不预测当前录取概率。高校录取记录已扩大迁移；专业录取仅覆盖已导入专业实例。缺失值不等于 0。" type="warning" :closable="false"/>
<div class="page-surface archive-panel"><div class="archive-tabs"><el-radio-group v-model="mode" @change="loadSchools"><el-radio-button value="school">高校录取</el-radio-button><el-radio-button value="major">专业录取</el-radio-button></el-radio-group><RouterLink to="/fractional">查看一分一段 ↗</RouterLink></div>
<div class="filters" v-loading="loading"><el-select v-model="filters.university_id" placeholder="高校" aria-label="高校" filterable clearable @change="changed('university_id')"><el-option v-for="o in options('university_id')" :key="o.value" :label="o.label" :value="o.value"/></el-select><el-select v-if="mode==='major'" v-model="offering" placeholder="该校专业实例" aria-label="该校专业实例" filterable @change="changeOffering"><el-option v-for="o in offerings" :key="o.entity_id" :label="o.name+(o.degree?' · '+o.degree:'')" :value="o.entity_id"/></el-select><el-select v-for="[key,label] in fields.slice(1)" :key="key" v-model="filters[key]" :placeholder="label" :aria-label="label" :disabled="!coverage.length" clearable filterable @change="changed(key)"><el-option v-for="o in options(key)" :key="o.value" :label="o.label" :value="o.value"/></el-select><el-button type="primary" :disabled="!ready||loading" :loading="busy" @click="search()">查询分数</el-button></div><p class="subtle-notice">{{schools.length}} 所高校有当前类型记录。先选高校{{mode==='major'?'和专业实例':''}}，再选择该校真实存在的省份、类别与批次。</p>
<el-alert v-if="error" :title="error" type="error" :closable="false"><el-button size="small" @click="schools.length?(filters.university_id?loadConditions():loadSchools()):loadSchools()">重试加载</el-button></el-alert>
<el-table max-height="560" v-loading="busy" :data="rows" empty-text="请选择覆盖条件后查询；没有记录不代表不招生。"><el-table-column prop="year" label="年份" width="80"/><el-table-column prop="category" label="类别"/><el-table-column prop="batch" label="批次" min-width="120"/><el-table-column prop="enrollment_type" label="招生类型" min-width="100"/><el-table-column label="分数"><template #default="s">{{s.row.score??'暂无'}}</template></el-table-column><el-table-column label="位次"><template #default="s">{{s.row.rank??'暂无'}}</template></el-table-column><el-table-column prop="low_score_raw" label="原始值" min-width="120"/><el-table-column prop="parse_status" label="解析状态" min-width="100"/></el-table><el-button v-if="next" class="load-more" :loading="busy" @click="search(true)">加载更多</el-button>
<ChartView v-if="comparable" :option="chart"/><p v-else class="subtle-notice">相同招生类型、留空年份、同年记录唯一且分页完整时显示趋势；不跨类别、批次拼接或补全分数。</p></div></section></template>
