<script setup lang="ts">
import { ref,onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { api,data,type Entity,type History,type Page } from '../api'
import { useAuthStore } from '../stores/auth'
const auth=useAuthStore(),router=useRouter(),favorites=ref<Entity[]>([]),history=ref<History[]>([]),fn=ref<string|null>(null),hn=ref<string|null>(null)
async function load(what='all',append=false){if(what!=='history'){const r=await data<Page>('/favorites',{before:append?fn.value:undefined});favorites.value=append?[...favorites.value,...r.items]:r.items;fn.value=r.next_cursor}if(what!=='favorites'){const r=await data<Page<History>>('/search-history',{before:append?hn.value:undefined});history.value=append?[...history.value,...r.items]:r.items;hn.value=r.next_cursor}}
async function remove(id:string){await api.delete('/favorites/'+id);load('favorites')}
async function clear(){await api.delete('/search-history');load('history')}
async function logout(){await auth.logout();router.push('/login')}
onMounted(()=>load())
</script>
<template><section><div class="account-header"><p class="eyebrow">MY EXPLORATION</p><h1>个人中心</h1><p>{{auth.user?.username}} · {{auth.user?.email||'未设置邮箱'}}</p><el-button @click="logout">退出登录</el-button></div><div class="content-panel"><h2>我的收藏</h2><el-table :data="favorites"><el-table-column prop="name" label="名称"/><el-table-column prop="type" label="类型"/><el-table-column label="操作"><template #default="s"><RouterLink :to="`/${s.row.type==='University'?'universities':'majors'}/${s.row.entity_id}`">详情</RouterLink> <el-button @click="remove(s.row.entity_id)">取消收藏</el-button></template></el-table-column></el-table><el-button v-if="fn" @click="load('favorites',true)">更多收藏</el-button><h2>搜索历史</h2><el-button @click="clear">清除个人历史</el-button><el-table :data="history"><el-table-column prop="query_text" label="查询"/><el-table-column prop="created_at" label="时间"/><el-table-column label="恢复"><template #default="s"><RouterLink :to="{path:'/'+s.row.route,query:s.row.filters}">恢复搜索条件</RouterLink></template></el-table-column></el-table><el-button v-if="hn" @click="load('history',true)">更多历史</el-button><p><RouterLink to="/chat">继续向知识助手提问 ✧</RouterLink></p><p class="subtle-notice">问答记录仅在当前浏览器内存中暂存，刷新或退出后不保留。</p></div></section></template>
