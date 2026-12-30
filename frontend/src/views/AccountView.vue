<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, data, type Entity, type History, type Page } from '../api'
import AppIcon from '../components/AppIcon.vue'
import { useAuthStore } from '../stores/auth'
import { useChatStore } from '../stores/chat'
import { useFavoritesStore } from '../stores/favorites'

const auth = useAuthStore()
const chat = useChatStore()
const favs = useFavoritesStore()
const router = useRouter()

const activeTab = ref<'favorites' | 'memory' | 'history'>('favorites')
const favorites = ref<Entity[]>([])
const history = ref<History[]>([])
const fn = ref<string | null>(null)
const hn = ref<string | null>(null)

async function load(what = 'all', append = false) {
  if (what !== 'history') {
    const r = await data<Page>('/favorites', { before: append ? fn.value : undefined })
    favorites.value = append ? [...favorites.value, ...r.items] : r.items
    fn.value = r.next_cursor
  }
  if (what !== 'favorites') {
    const r = await data<Page<History>>('/search-history', { before: append ? hn.value : undefined })
    history.value = append ? [...history.value, ...r.items] : r.items
    hn.value = r.next_cursor
  }
}

async function remove(id: string) {
  await favs.toggle(id)
  load('favorites')
}

async function clearHistory() {
  await api.delete('/search-history')
  load('history')
}

async function logout() {
  await auth.logout()
  router.push('/login')
}

onMounted(() => {
  load()
  chat.loadMemories(chat.showMemoryHistory)
})
</script>

<template>
  <section>
    <div class="account-header">
      <div class="account-user-row">
        <span class="account-avatar">{{ auth.user?.username.slice(0, 1).toUpperCase() || 'U' }}</span>
        <div>
          <p class="eyebrow"><span class="eyebrow-dot"></span>MY PERSONAL SPACE</p>
          <h1>{{ auth.user?.username }}</h1>
          <p>{{ auth.user?.email || '未设置邮箱' }} · 已同步收藏、检索记录与双层长期记忆</p>
        </div>
      </div>

      <div style="display: flex; gap: 10px; flex-wrap: wrap">
        <RouterLink to="/chat" class="primary-button">
          <AppIcon name="sparkles" :size="15" />
          <span>前往 AI 问答</span>
        </RouterLink>
        <button type="button" class="ghost-button" @click="logout">
          <AppIcon name="logout" :size="15" />
          <span>退出登录</span>
        </button>
      </div>
    </div>

    <div class="account-tabs" role="tablist">
      <button type="button" :class="{ active: activeTab === 'favorites' }" @click="activeTab = 'favorites'">
        <AppIcon name="heart" :size="14" />
        <span>我的收藏（{{ favorites.length }}）</span>
      </button>
      <button type="button" :class="{ active: activeTab === 'memory' }" @click="activeTab = 'memory'">
        <AppIcon name="brain" :size="14" />
        <span>长期偏好记忆（{{ chat.longTermMemories.filter((m) => m.status === 'active').length }}）</span>
      </button>
      <button type="button" :class="{ active: activeTab === 'history' }" @click="activeTab = 'history'">
        <AppIcon name="history" :size="14" />
        <span>搜索历史（{{ history.length }}）</span>
      </button>
    </div>

    <div v-if="activeTab === 'favorites'" class="content-panel">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px">
        <h2 style="margin: 0">已收藏的高校与专业</h2>
        <RouterLink to="/universities" style="font-size: 13px">继续浏览高校目录 ↗</RouterLink>
      </div>
      <el-table :data="favorites" empty-text="还没有收藏任何高校或专业，可在目录页点击心形图标收藏。">
        <el-table-column prop="name" label="名称" min-width="180" />
        <el-table-column label="类型" width="130">
          <template #default="s">
            <el-tag size="small" :type="s.row.type === 'University' ? 'success' : 'info'">
              {{ s.row.type === 'University' ? '高校' : s.row.type === 'MajorOffering' ? '校内开设' : '专业概念' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="210">
          <template #default="s">
            <RouterLink
              :to="`/${s.row.type === 'University' ? 'universities' : 'majors'}/${s.row.entity_id}`"
              style="margin-right: 14px; font-weight: 550"
            >
              查看详情 ↗
            </RouterLink>
            <el-button size="small" text type="danger" @click="remove(s.row.entity_id)">取消收藏</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-button v-if="fn" class="load-more" @click="load('favorites', true)">加载更多收藏</el-button>
    </div>

    <div v-else-if="activeTab === 'memory'" class="content-panel">
      <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 10px">
        <div>
          <h2 style="margin: 0">双时态长期偏好记忆</h2>
          <p class="subtle-notice" style="margin: 4px 0 0">
            存储于 MySQL 独立持久化表，分数或意向变化时旧值自动转为「已更替」而非静默丢失，随时可删除。
          </p>
        </div>
        <div style="display: flex; align-items: center; gap: 14px">
          <label style="display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; color: var(--muted); cursor: pointer">
            <input v-model="chat.showMemoryHistory" type="checkbox" style="accent-color: var(--green)" />
            <span>含已更替演进记录</span>
          </label>
          <el-button v-if="chat.longTermMemories.length" size="small" type="danger" plain @click="chat.clearLongTermMemories()">
            清空全部记忆
          </el-button>
        </div>
      </div>

      <el-table :data="chat.longTermMemories" empty-text="当前没有长期偏好记忆，在 AI 问答中说明个人考情后会自动记录。">
        <el-table-column prop="display_label" label="偏好维度" width="130" />
        <el-table-column prop="fact_value" label="记录内容" min-width="150" />
        <el-table-column label="状态" width="110">
          <template #default="s">
            <el-tag size="small" :type="s.row.status === 'active' ? 'success' : 'info'">
              {{ s.row.status === 'active' ? '当前生效' : '已更替' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="source_query" label="来源问句" min-width="220" show-overflow-tooltip />
        <el-table-column label="操作" width="100">
          <template #default="s">
            <el-button v-if="s.row.status === 'active'" size="small" text type="danger" @click="chat.deleteMemory(s.row.id)">
              删除
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <div v-else class="content-panel">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px">
        <h2 style="margin: 0">个人搜索历史</h2>
        <el-button v-if="history.length" size="small" plain @click="clearHistory">清除全部历史</el-button>
      </div>
      <el-table :data="history" empty-text="暂无搜索历史记录。">
        <el-table-column label="查询词" min-width="180">
          <template #default="s">{{ s.row.query_text || '（仅条件筛选）' }}</template>
        </el-table-column>
        <el-table-column prop="created_at" label="时间" width="190" />
        <el-table-column label="恢复检索" width="150">
          <template #default="s">
            <RouterLink :to="{ path: '/' + s.row.route, query: s.row.filters }" style="font-weight: 550">
              恢复搜索条件 ↗
            </RouterLink>
          </template>
        </el-table-column>
      </el-table>
      <el-button v-if="hn" class="load-more" @click="load('history', true)">加载更多历史</el-button>
      <p class="subtle-notice" style="margin-top: 14px">
        说明：单次对话正文仅保存在当前浏览器内存中，刷新或退出后自动清空；长期偏好记忆按需管理。
      </p>
    </div>
  </section>
</template>
