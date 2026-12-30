import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import 'element-plus/theme-chalk/dark/css-vars.css'

import './theme'
import './styles/tokens.css'
import './styles/base.css'
import './styles/layout.css'
import './styles/components.css'
import './styles/views.css'
import './styles/chat.css'

import App from './App.vue'
import router from './router'
import { useAuthStore } from './stores/auth'

createApp(App).use(createPinia()).use(router).use(ElementPlus).mount('#app')

window.addEventListener('eg-auth-expired', () => {
  useAuthStore().user = null
  if (router.currentRoute.value.meta.private) router.replace('/login')
})
