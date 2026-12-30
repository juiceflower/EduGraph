<script setup lang="ts">
import { computed, ref } from 'vue'
import { RouterLink, RouterView, useRoute } from 'vue-router'
import AppIcon from './components/AppIcon.vue'
import BrandLogo from './components/BrandLogo.vue'
import CommandPalette from './components/CommandPalette.vue'
import { areaFor, contextualNavigation, primaryNavigation } from './navigation'
import { useAuthStore } from './stores/auth'
import { theme, toggleTheme } from './theme'

const route = useRoute()
const auth = useAuthStore()
const cmdOpen = ref(false)

const area = computed(() => areaFor(route.path, route.query.from))
const section = computed(() => primaryNavigation.find((n) => n.path === area.value))
const tabs = computed(() => contextualNavigation(area.value))
const isChatPage = computed(() => route.path === '/chat')
const leaf = computed(() =>
  route.path === '/map'
    ? '地图找校'
    : route.path === '/fractional'
      ? '一分一段表'
      : route.path === '/graph' && area.value !== '/graph'
        ? '关系探索'
        : route.path.startsWith('/universities/')
          ? '高校详情'
          : route.path.startsWith('/majors/')
            ? '专业详情'
            : route.path === '/account'
              ? '个人中心'
              : route.path === '/status'
                ? '工程状态'
                : '',
)
</script>

<template>
  <template v-if="route.path === '/login'">
    <button
      class="theme-btn floating-login"
      :aria-label="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
      @click="toggleTheme"
    >
      <AppIcon :name="theme === 'dark' ? 'sun' : 'moon'" :size="15" />
      <span>{{ theme === 'dark' ? '浅色' : '深色' }}</span>
    </button>
    <RouterView />
  </template>

  <div v-else class="app-shell">
    <aside class="side-nav">
      <RouterLink class="brand" to="/">
        <BrandLogo :size="36" />
        <span>
          <span class="brand-wordmark">Edu<b>Graph</b></span>
          <small>高校知识图谱 · GraphRAG</small>
        </span>
      </RouterLink>

      <p class="nav-section-label">核心导航</p>
      <nav aria-label="主导航">
        <RouterLink
          v-for="n in primaryNavigation"
          :key="n.path"
          :to="n.path"
          :aria-label="n.label"
          :aria-current="area === n.path ? 'page' : undefined"
          :class="{ 'task-active': area === n.path }"
        >
          <AppIcon :name="n.icon" :size="16" />
          <span>{{ n.label }}</span>
          <span v-if="n.badge" class="nav-badge">{{ n.badge }}</span>
          <AppIcon v-else name="arrow-up-right" :size="14" class="nav-arrow" />
        </RouterLink>
        <RouterLink class="mobile-personal" to="/account" aria-label="个人中心">
          <AppIcon name="user" :size="16" />
          <span>个人中心</span>
        </RouterLink>
      </nav>

      <div class="nav-bottom">
        <div class="side-promo">
          <div class="side-promo-head">
            <span class="live-dot"></span>
            <span>Agentic 多步核验引擎</span>
          </div>
          <p>支持混合向量专业发现、跨校图谱对比、声明级 NLI 核验与双层长期记忆。</p>
          <RouterLink to="/chat" class="side-promo-cta">
            <span>进入 AI 工作台</span>
            <AppIcon name="arrow-right" :size="13" />
          </RouterLink>
        </div>

        <RouterLink
          to="/account"
          class="personal-nav"
          :class="{ 'task-active': route.path === '/account' }"
          aria-label="个人中心"
        >
          <b>{{ auth.user?.username.slice(0, 1).toUpperCase() || '我' }}</b>
          <span>
            <strong>{{ auth.user?.username || '我的空间' }}</strong>
            <small>{{ auth.user ? '收藏 · 记忆 · 历史' : '登录后同步收藏与记忆' }}</small>
          </span>
          <AppIcon name="arrow-up-right" :size="14" />
        </RouterLink>
      </div>
    </aside>

    <div class="app-body">
      <header class="topbar">
        <div class="breadcrumb">
          <RouterLink to="/">首页</RouterLink>
          <template v-if="section && area !== '/'">
            <span class="crumb-sep">/</span>
            <RouterLink :to="section.path" :class="{ 'crumb-current': !leaf }">{{ section.label }}</RouterLink>
          </template>
          <template v-if="leaf">
            <span class="crumb-sep">/</span>
            <span class="crumb-current">{{ leaf }}</span>
          </template>
        </div>

        <div class="header-actions">
          <button
            type="button"
            class="cmd-trigger"
            aria-label="打开全局快速检索"
            @click="cmdOpen = true"
          >
            <AppIcon name="search" :size="14" />
            <span>快速检索高校、专业或功能…</span>
            <kbd>Ctrl K</kbd>
          </button>

          <RouterLink to="/status" class="snapshot-pill" title="查看数据库与 RAG 引擎状态">
            <span class="live-dot"></span>
            <span>142万图谱快照</span>
          </RouterLink>

          <button
            type="button"
            class="theme-btn"
            :aria-label="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
            @click="toggleTheme"
          >
            <AppIcon :name="theme === 'dark' ? 'sun' : 'moon'" :size="15" />
            <span>{{ theme === 'dark' ? '浅色' : '深色' }}</span>
          </button>

          <RouterLink v-if="auth.user" to="/account" class="user-chip">
            <b>{{ auth.user.username.slice(0, 1).toUpperCase() }}</b>
            <span>{{ auth.user.username }}</span>
          </RouterLink>
          <RouterLink v-else :to="{ path: '/login', query: { redirect: route.fullPath } }" class="login-pill">
            <span>登录 / 注册</span>
            <AppIcon name="arrow-up-right" :size="14" />
          </RouterLink>
        </div>
      </header>

      <main :class="{ 'is-chat-main': isChatPage }">
        <nav v-if="tabs.length" class="task-tabs" aria-label="当前任务工具">
          <RouterLink
            v-for="tab in tabs"
            :key="tab.path"
            :to="tab.path"
            :class="{ selected: route.path === tab.path }"
            :aria-current="route.path === tab.path ? 'page' : undefined"
          >
            <AppIcon :name="tab.icon" :size="14" />
            <span>{{ tab.label }}</span>
          </RouterLink>
          <span>{{ area === '/scores' ? '先确认年份与招生口径，再核对真实记录' : '不同找校方式，连接同一份高校图谱目录' }}</span>
        </nav>

        <RouterView v-slot="{ Component, route: currentRoute }">
          <Transition name="page-fade" mode="out-in">
            <component :is="Component" :key="currentRoute.path" />
          </Transition>
        </RouterView>
      </main>

      <footer class="site-footer">
        <span>EduGraph 3.0 · 高校知识图谱与可验证 Agentic GraphRAG</span>
        <span>历史快照仅供研究参考 · 不做录取概率预测 · <RouterLink to="/status">服务状态</RouterLink></span>
      </footer>
    </div>

    <CommandPalette v-model="cmdOpen" />
  </div>
</template>
