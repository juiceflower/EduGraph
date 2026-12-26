<script setup lang="ts">
import { onMounted } from 'vue'
import { ElAlert, ElButton, ElTag } from 'element-plus'
import 'element-plus/es/components/alert/style/css'
import 'element-plus/es/components/button/style/css'
import 'element-plus/es/components/tag/style/css'
import { useHealthStore } from '../stores/health'

const health = useHealthStore()
onMounted(() => health.refresh())
</script>

<template>
  <section>
    <p class="eyebrow">服务连接</p><h1>工程状态</h1>
    <p>查看后端及独立数据库的实时连接状态。</p>
    <ElButton type="primary" :loading="health.loading" @click="health.refresh">刷新状态</ElButton>
    <ElAlert v-if="health.error" :title="health.error" type="warning" :closable="false" show-icon />
    <div v-if="health.result" class="status-list" data-testid="health-result">
      <div v-for="(value, name) in health.result.dependencies" :key="name" class="status-row">
        <strong>{{ name }}</strong><ElTag :type="value.status === 'up' ? 'success' : 'danger'">{{ value.status === 'up' ? '已连接' : '未就绪' }}</ElTag>
      </div>
      <p>数据版本：{{ health.result.data_version }}</p>
      <p class="request-id">请求编号：{{ health.requestId }}</p>
    </div>
  </section>
</template>
