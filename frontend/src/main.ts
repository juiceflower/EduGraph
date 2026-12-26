import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import './style.css'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import 'element-plus/theme-chalk/dark/css-vars.css'
import './theme'
import './chat.css'

createApp(App).use(createPinia()).use(router).use(ElementPlus).mount('#app')

import { useAuthStore } from './stores/auth'
window.addEventListener('eg-auth-expired',()=>{useAuthStore().user=null;if(router.currentRoute.value.meta.private)router.replace('/login')})
