import { defineStore } from 'pinia'
import { ref, watch } from 'vue'
import { api, data, type Entity, type Page } from '../api'
import { useAuthStore } from './auth'

/** 跨卡片、详情页与个人中心共享的轻量收藏同步仓库（仅在登录后懒加载）。 */
export const useFavoritesStore = defineStore('favorites', () => {
  const auth = useAuthStore()
  const ids = ref<Set<string>>(new Set())
  const hydrated = ref(false)
  const pending = ref<Set<string>>(new Set())

  async function hydrate() {
    if (!auth.user || hydrated.value) return
    hydrated.value = true
    try {
      const collected = new Set<string>()
      let cursor: string | undefined
      for (let i = 0; i < 4; i++) {
        const res = await data<Page<Entity>>('/favorites', { before: cursor, limit: 50 })
        for (const item of res.items) collected.add(item.entity_id)
        if (!res.next_cursor) break
        cursor = res.next_cursor
      }
      ids.value = collected
    } catch {
      hydrated.value = false
    }
  }

  watch(
    () => auth.user?.id,
    (next) => {
      ids.value = new Set()
      hydrated.value = false
      if (next) hydrate()
    },
    { immediate: true },
  )

  function isSaved(entityId: string): boolean {
    return ids.value.has(entityId)
  }

  function isBusy(entityId: string): boolean {
    return pending.value.has(entityId)
  }

  async function toggle(entityId: string): Promise<boolean> {
    if (pending.value.has(entityId)) return isSaved(entityId)
    const nextBusy = new Set(pending.value)
    nextBusy.add(entityId)
    pending.value = nextBusy
    const currentlySaved = ids.value.has(entityId)
    try {
      if (currentlySaved) {
        await api.delete(`/favorites/${entityId}`)
        const copy = new Set(ids.value)
        copy.delete(entityId)
        ids.value = copy
        return false
      } else {
        await api.post('/favorites', { entity_id: entityId })
        const copy = new Set(ids.value)
        copy.add(entityId)
        ids.value = copy
        return true
      }
    } finally {
      const doneBusy = new Set(pending.value)
      doneBusy.delete(entityId)
      pending.value = doneBusy
    }
  }

  return { ids, hydrated, hydrate, isSaved, isBusy, toggle }
})
