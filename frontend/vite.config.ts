import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig(({ mode }) => {
  // Only VITE_ variables are available to the client. Never read root .env secrets.
  const env = loadEnv(mode, process.cwd(), 'VITE_')
  return {
    plugins: [vue()],
    server: {
      // 问答后端总预算90秒；代理与前端须留出冷启动余量，普通Axios查询仍为10秒。
      proxy: { '/api': { target: env.VITE_API_TARGET || 'http://127.0.0.1:8100', changeOrigin: true,proxyTimeout:120000,timeout:120000 } },
    },
  }
})
