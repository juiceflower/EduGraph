<script setup lang="ts">
import { ref } from 'vue'
import { useRouter,useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api,type Entity } from '../api'
import { useAuthStore } from '../stores/auth'
const props=defineProps<{item:Entity}>(),saved=ref(false),busy=ref(false),auth=useAuthStore(),router=useRouter(),route=useRoute()
async function toggle(){if(!auth.user){router.push({path:'/login',query:{redirect:route.fullPath}});return}busy.value=true;try{if(saved.value)await api.delete('/favorites/'+props.item.entity_id);else await api.post('/favorites',{entity_id:props.item.entity_id});saved.value=!saved.value;ElMessage.success(saved.value?'已加入我的收藏':'已取消收藏')}finally{busy.value=false}}
</script>
<template><el-button :aria-label="saved?'取消收藏':'收藏'" :loading="busy" type="primary" plain @click="toggle">{{saved?'♥ 已收藏':'♡ 收藏'+(item.type==='University'?'学校':'专业')}}</el-button></template>
