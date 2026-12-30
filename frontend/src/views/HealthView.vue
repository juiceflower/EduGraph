<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { data } from '../api'
import type { RagStatus } from '../chat'
import AppIcon from '../components/AppIcon.vue'
import PageHeading from '../components/PageHeading.vue'
import { useHealthStore } from '../stores/health'

const health = useHealthStore()
const ragStatus = ref<RagStatus | null>(null)

async function refreshAll() {
  await health.refresh()
  try {
    ragStatus.value = await data<RagStatus>('/rag/status')
  } catch {
    ragStatus.value = null
  }
}

onMounted(() => refreshAll())
</script>

<template>
  <section>
    <PageHeading
      title="工程状态与引擎健康"
      kicker="SYSTEM OBSERVABILITY"
      description="实时查看 Neo4j 图谱、MySQL 业务库、Redis 缓存与 Agentic GraphRAG 3.0 检索索引的运行状态。"
      stamp="HEALTH / READY"
    />

    <div style="display: flex; align-items: center; gap: 12px; flex-wrap: wrap">
      <el-button type="primary" :loading="health.loading" @click="refreshAll">
        <AppIcon name="refresh" :size="14" style="margin-right: 6px" />
        刷新实时状态
      </el-button>
      <span v-if="health.result" class="subtle-notice">
        当前知识快照版本：<strong>{{ health.result.data_version }}</strong>
      </span>
    </div>

    <el-alert v-if="health.error" :title="health.error" type="warning" :closable="false" show-icon />

    <div v-if="health.result" data-testid="health-result">
      <div class="status-grid">
        <div v-for="(value, name) in health.result.dependencies" :key="name" class="status-card">
          <div class="status-card-head">
            <div style="display: flex; align-items: center; gap: 8px">
              <AppIcon name="database" :size="17" />
              <strong>{{ name }}</strong>
            </div>
            <el-tag :type="value.status === 'up' ? 'success' : 'danger'" effect="light">
              {{ value.status === 'up' ? '运行正常' : '未就绪' }}
            </el-tag>
          </div>
          <span class="subtle-notice">
            {{
              name === 'neo4j'
                ? '142万图谱实体、278万关系与 67,267 证据索引'
                : name === 'mysql'
                  ? '用户认证、收藏、搜索历史与双时态长期记忆表'
                  : '热点缓存、会话焦点、滑动窗口限流与 Lua 锁'
            }}
          </span>
        </div>
      </div>

      <div v-if="ragStatus" class="content-panel" style="margin-top: 20px">
        <p class="eyebrow"><span class="eyebrow-dot"></span>AGENTIC GRAPHRAG 3.0 ENGINE</p>
        <h2>检索与推理组件就绪度</h2>
        <div class="archive-kpi-row">
          <div class="archive-kpi">
            <span>本地证据与向量索引</span>
            <strong>{{ ragStatus.evidence_count.toLocaleString() }} 条</strong>
          </div>
          <div class="archive-kpi">
            <span>目录稠密向量（36,867 × 768）</span>
            <strong>{{ ragStatus.catalog_vectors_ready ? '已同步就绪' : '未构建' }}</strong>
          </div>
          <div class="archive-kpi">
            <span>Agentic 6 工具编排</span>
            <strong>{{ ragStatus.agentic_enabled ? '已启用' : '已关闭' }}</strong>
          </div>
        </div>
        <p class="subtle-notice" style="margin-top: 12px">{{ ragStatus.notice }}</p>
      </div>

      <p class="request-id" style="margin-top: 14px">诊断请求编号：{{ health.requestId }}</p>
    </div>
  </section>
</template>
