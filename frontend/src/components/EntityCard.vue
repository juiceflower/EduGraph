<script setup lang="ts">
import { computed,ref } from 'vue'
import { useRouter } from 'vue-router'
import { api,type Entity } from '../api'
import { useAuthStore } from '../stores/auth'
import { ElMessage } from 'element-plus'
const props=defineProps<{item:Entity}>(),router=useRouter(),auth=useAuthStore(),saved=ref(false),saving=ref(false)
const school=computed(()=>props.item.type==='University'),place=computed(()=>props.item.city_name||props.item.province_name||'地区资料待补充')
function link(item:Entity){return `/${item.type==='University'?'universities':'majors'}/${item.entity_id}`}
async function save(){if(!auth.user){router.push({path:'/login',query:{redirect:router.currentRoute.value.fullPath}});return}if(saving.value||saved.value)return;saving.value=true;try{await api.post('/favorites',{entity_id:props.item.entity_id});saved.value=true;ElMessage.success('已加入我的收藏')}finally{saving.value=false}}
</script>
<template><article class="entity-card"><div class="card-top"><span class="entity-emblem" :class="{major:!school}">{{item.name.slice(0,2)}}</span><button class="save-button" :class="{saved}" :aria-label="saved?'已收藏':'收藏'" :disabled="saving" @click="save">{{saved?'♥':'♡'}}</button></div><span class="card-kind">{{school?'UNIVERSITY':item.type==='MajorOffering'?'MAJOR OFFERING':'MAJOR CONCEPT'}}</span><RouterLink :to="link(item)" class="entity-title"><h3>{{item.name}}</h3></RouterLink><p class="entity-place">{{school?'⌖ '+place:(item.degree||'培养层次待补充')+' · '+(item.duration||'学制见开设实例')}}</p><div class="entity-tags"><span v-for="tag in (item.honor_tags||[]).slice(0,3)" :key="tag">{{tag}}</span><span v-if="!school">{{item.type==='MajorOffering'?'校内开设实例':'分类范围内的专业概念'}}</span><span v-if="school&&!item.honor_tags?.length" class="muted-tag">历史高校资料</span></div><div class="card-bottom"><span>{{school?'了解学校与专业':'查看详情与关联高校'}}</span><RouterLink :to="link(item)" aria-label="查看详情">↗</RouterLink></div></article></template>
