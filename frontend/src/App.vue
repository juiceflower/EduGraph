<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink,RouterView,useRoute } from 'vue-router'
import { useAuthStore } from './stores/auth'
import { theme,toggleTheme } from './theme'
import { primaryNavigation,areaFor,contextualNavigation } from './navigation'
const route=useRoute(),auth=useAuthStore()
const area=computed(()=>areaFor(route.path,route.query.from))
const section=computed(()=>primaryNavigation.find(n=>n.path===area.value))
const tabs=computed(()=>contextualNavigation(area.value))
const leaf=computed(()=>route.path==='/map'?'地图找校':route.path==='/fractional'?'一分一段表':route.path==='/graph'?'关系探索':route.path.startsWith('/universities/')?'高校详情':route.path.startsWith('/majors/')?'专业详情':route.path==='/account'?'个人中心':route.path==='/status'?'服务状态':'')
</script>
<template>
  <button class="theme-toggle" :class="{'on-login':route.path==='/login'}" :aria-label="theme==='dark'?'切换到浅色模式':'切换到深色模式'" @click="toggleTheme"><span aria-hidden="true">{{theme==='dark'?'☀':'☾'}}</span><span>{{theme==='dark'?'浅色':'深色'}}</span></button>
  <RouterView v-if="route.path==='/login'"/>
  <div v-else class="app-shell">
    <aside class="side-nav">
      <RouterLink class="brand" to="/"><span class="brand-mark">E<span>g</span></span><span>EduGraph<small>高校知识与信息服务</small></span></RouterLink>
      <p class="nav-caption">从你的问题出发</p>
      <nav aria-label="主导航">
        <RouterLink v-for="n in primaryNavigation" :key="n.path" :to="n.path" :aria-label="n.label" :aria-current="area===n.path?'page':undefined" :class="{'task-active':area===n.path}"><span class="task-icon" aria-hidden="true">{{n.icon}}</span>{{n.label}}<span class="nav-arrow" aria-hidden="true">↗</span></RouterLink>
        <RouterLink class="mobile-personal" to="/account" aria-label="个人中心"><span class="task-icon" aria-hidden="true">○</span>个人中心</RouterLink>
      </nav>
      <div class="nav-bottom">
        <div class="side-note"><span class="live-dot"></span>有问题，不必从头翻找<p>先找学校与专业，<br>再用资料和证据深入了解。</p><RouterLink to="/chat">向知识助手提问 →</RouterLink></div>
        <RouterLink to="/account" class="personal-nav" :class="{'task-active':route.path==='/account'}" aria-label="个人中心"><b>{{auth.user?.username.slice(0,1).toUpperCase()||'○'}}</b><span>{{auth.user?.username||'我的空间'}}<small>{{auth.user?'收藏与搜索记录':'登录后保存你的发现'}}</small></span><span aria-hidden="true">↗</span></RouterLink>
      </div>
    </aside>
    <div class="app-body">
      <header class="topbar">
        <div class="breadcrumb"><RouterLink to="/">首页</RouterLink><template v-if="section&&area!=='/'"><span>/</span><RouterLink :to="section.path">{{section.label}}</RouterLink></template><template v-if="leaf"><span>/</span>{{leaf}}</template></div>
        <div class="header-actions"><span class="snapshot-pill"><i></i>历史资料库</span><RouterLink v-if="auth.user" to="/account" class="user-chip"><b>{{auth.user.username.slice(0,1).toUpperCase()}}</b>{{auth.user.username}}</RouterLink><RouterLink v-else :to="{path:'/login',query:{redirect:route.fullPath}}" class="login-link">登录 / 注册 ↗</RouterLink></div>
      </header>
      <main><nav v-if="tabs.length" class="task-tabs" aria-label="当前任务工具"><RouterLink v-for="tab in tabs" :key="tab.path" :to="tab.path" :class="{selected:route.path===tab.path}" :aria-current="route.path===tab.path?'page':undefined">{{tab.label}}</RouterLink><span>{{area==='/scores'?'先确认年份与招生口径，再查看数据':'不同找校方式，连接同一份高校目录'}}</span></nav><RouterView/></main>
      <footer class="site-footer"><span>EduGraph · 让教育信息彼此连接</span><span>历史资料仅供研究参考 · <RouterLink to="/status">服务状态</RouterLink></span></footer>
    </div>
  </div>
</template>
