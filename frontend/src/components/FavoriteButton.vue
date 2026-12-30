<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { type Entity } from '../api'
import { useAuthStore } from '../stores/auth'
import { useFavoritesStore } from '../stores/favorites'
import AppIcon from './AppIcon.vue'

const props = defineProps<{ item: Entity }>()
const auth = useAuthStore()
const favs = useFavoritesStore()
const router = useRouter()
const route = useRoute()

const saved = computed(() => favs.isSaved(props.item.entity_id))
const busy = computed(() => favs.isBusy(props.item.entity_id))

async function toggle() {
  if (!auth.user) {
    router.push({ path: '/login', query: { redirect: route.fullPath } })
    return
  }
  const nowSaved = await favs.toggle(props.item.entity_id)
  ElMessage.success(nowSaved ? '已加入我的收藏' : '已取消收藏')
}
</script>

<template>
  <button
    type="button"
    class="ghost-button"
    :style="saved ? 'border-color: var(--green-border); background: var(--green-soft); color: var(--green);' : undefined"
    :aria-label="saved ? '取消收藏' : '收藏'"
    :disabled="busy"
    @click="toggle"
  >
    <AppIcon :name="saved ? 'heart-filled' : 'heart'" :size="15" />
    <span>{{ saved ? '已收藏' : '收藏' + (item.type === 'University' ? '学校' : '专业') }}</span>
  </button>
</template>
