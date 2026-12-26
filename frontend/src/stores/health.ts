import { defineStore } from 'pinia'
import axios from 'axios'
import { getHealth, type Health } from '../api'

export const useHealthStore = defineStore('health', {
  state: () => ({ result: null as Health | null, requestId: '', loading: false, error: '' }),
  actions: {
    async refresh() {
      this.loading = true
      this.error = ''
      try {
        const response = await getHealth()
        this.result = response.data
        this.requestId = response.request_id
      } catch (error) {
        if (axios.isAxiosError(error) && error.response?.data?.data?.dependencies) {
          this.result = error.response.data.data as Health
          this.requestId = error.response.data.request_id || ''
          this.error = '部分服务尚未就绪，请检查数据库和后端日志。'
        } else {
          this.result = null
          this.error = '无法连接后端，请确认 FastAPI 已启动。'
        }
      } finally {
        this.loading = false
      }
    },
  },
})
