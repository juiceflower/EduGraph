<script setup lang="ts">
import { ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import AppIcon from '../components/AppIcon.vue'
import BrandLogo from '../components/BrandLogo.vue'
import { useAuthStore } from '../stores/auth'

const mode = ref(false)
const username = ref('')
const password = ref('')
const email = ref('')
const busy = ref(false)
const error = ref('')
const router = useRouter()
const route = useRoute()
const auth = useAuthStore()

async function submit() {
  if (busy.value) return
  error.value = ''
  if (username.value.trim().length < 3 || password.value.length < 10) {
    error.value = '请填写至少 3 位的用户名和至少 10 位的密码'
    return
  }
  busy.value = true
  try {
    if (mode.value) {
      await api.post('/auth/register', {
        username: username.value.trim(),
        password: password.value,
        email: email.value.trim() || null,
      })
    }
    await auth.login(username.value.trim(), password.value)
    const target = String(route.query.redirect || '/chat')
    await router.push(target.startsWith('/') && !target.startsWith('//') ? target : '/chat')
  } catch (e: any) {
    error.value = e.response?.data?.message || '暂时无法登录，请检查网络后重试'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="auth-layout">
    <div class="auth-story">
      <RouterLink to="/" class="brand auth-brand">
        <BrandLogo :size="36" />
        <span class="brand-wordmark">Edu<b>Graph</b></span>
      </RouterLink>

      <div class="auth-story-copy">
        <p class="eyebrow"><span class="eyebrow-dot"></span>KNOWLEDGE OPENS POSSIBILITIES</p>
        <h1>你的下一站，<br />从<span>有据探索</span>开始。</h1>
        <p>
          连接高校图谱、专业开设、历史录取与 Agentic GraphRAG 问答。<br />
          登录后可保存个人收藏、检索轨迹与透明可管的双层长期偏好记忆。
        </p>
        <div class="auth-constellation">
          <span>高校</span>
          <i></i>
          <span>专业</span>
          <i></i>
          <span>图谱</span>
          <i></i>
          <span>你</span>
        </div>
      </div>

      <p class="auth-story-footer">EduGraph 3.0 · 为每一个认真思考未来的人而设计</p>
    </div>

    <div class="auth-form-side">
      <RouterLink to="/" class="back-home">
        <AppIcon name="arrow-left" :size="15" />
        <span>返回首页</span>
      </RouterLink>

      <section class="auth-panel">
        <p class="eyebrow"><span class="eyebrow-dot"></span>{{ mode ? 'CREATE ACCOUNT' : 'WELCOME BACK' }}</p>
        <h2>{{ mode ? '开启你的探索旅程' : '欢迎回到 EduGraph' }}</h2>
        <p>{{ mode ? '创建账号以启用 AI 问答、个人收藏与长期偏好记忆。' : '登录后继续你的高校探索与 Agentic AI 对话。' }}</p>

        <el-form label-position="top" @submit.prevent="submit">
          <el-form-item label="用户名">
            <el-input
              v-model="username"
              aria-label="用户名"
              placeholder="至少 3 位字母、数字或下划线"
              autocomplete="username"
              size="large"
            />
          </el-form-item>

          <el-form-item v-if="mode" label="邮箱（选填）">
            <el-input
              v-model="email"
              aria-label="邮箱"
              placeholder="用于记录你的账号信息"
              type="email"
              size="large"
            />
          </el-form-item>

          <el-form-item label="密码">
            <el-input
              v-model="password"
              aria-label="密码"
              type="password"
              placeholder="至少 10 位字符"
              :autocomplete="mode ? 'new-password' : 'current-password'"
              size="large"
              show-password
            />
          </el-form-item>

          <p v-if="error" class="form-error" role="alert">{{ error }}</p>

          <el-button class="auth-submit" type="primary" native-type="submit" :loading="busy" size="large">
            {{ mode ? '注册并进入' : '登 录' }}
          </el-button>
        </el-form>

        <div class="auth-switch">
          {{ mode ? '已经拥有账号？' : '第一次来到 EduGraph？' }}
          <el-button link type="primary" @click="mode = !mode; error = ''">
            {{ mode ? '直接登录' : '注册新账号' }}
          </el-button>
        </div>

        <p class="auth-privacy">
          浏览公共高校目录、地图、图谱与历史录取无需登录。<br />
          你的偏好记忆随时可在侧边栏或个人中心查看和删除。
        </p>
      </section>

      <span class="auth-copyright">EduGraph · 高校知识图谱与信息服务平台</span>
    </div>
  </div>
</template>
