<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { type Entity } from '../api'
import { useAuthStore } from '../stores/auth'
import { useFavoritesStore } from '../stores/favorites'
import AppIcon from './AppIcon.vue'

const props = defineProps<{ item: Entity }>()
const router = useRouter()
const auth = useAuthStore()
const favs = useFavoritesStore()

const school = computed(() => props.item.type === 'University')
const place = computed(() => props.item.city_name || props.item.province_name || '地区资料待补充')
const saved = computed(() => favs.isSaved(props.item.entity_id))
const saving = computed(() => favs.isBusy(props.item.entity_id))

function link(item: Entity) {
  return `/${item.type === 'University' ? 'universities' : 'majors'}/${item.entity_id}`
}

async function toggleSave() {
  if (!auth.user) {
    router.push({ path: '/login', query: { redirect: router.currentRoute.value.fullPath } })
    return
  }
  const nowSaved = await favs.toggle(props.item.entity_id)
  ElMessage.success(nowSaved ? '已加入我的收藏' : '已取消收藏')
}
</script>

<template>
  <article class="entity-card">
    <div class="card-top">
      <span class="entity-emblem" :class="{ major: !school }">{{ item.name.slice(0, 2) }}</span>
      <button
        type="button"
        class="save-button"
        :class="{ saved }"
        :aria-label="saved ? '取消收藏' : '收藏'"
        :disabled="saving"
        @click="toggleSave"
      >
        <AppIcon :name="saved ? 'heart-filled' : 'heart'" :size="16" />
      </button>
    </div>

    <span class="card-kind">
      {{ school ? 'UNIVERSITY' : item.type === 'MajorOffering' ? 'MAJOR OFFERING' : 'MAJOR CONCEPT' }}
    </span>

    <RouterLink :to="link(item)" class="entity-title">
      <h3>{{ item.name }}</h3>
    </RouterLink>

    <p class="entity-place">
      <AppIcon :name="school ? 'compass' : 'layers'" :size="13" />
      <span>{{ school ? place : (item.degree || '培养层次待补充') + ' · ' + (item.duration || '学制见开设实例') }}</span>
    </p>

    <div class="entity-tags">
      <span v-for="tag in (item.honor_tags || []).slice(0, 3)" :key="tag">{{ tag }}</span>
      <span v-if="!school">{{ item.type === 'MajorOffering' ? '校内开设实例' : '分类范围内的专业概念' }}</span>
      <span v-if="school && !item.honor_tags?.length" class="muted-tag">历史高校档案</span>
    </div>

    <div class="card-bottom">
      <span>{{ school ? '了解学校简介与专业' : '查看详情与开设高校' }}</span>
      <RouterLink :to="link(item)" aria-label="查看详情">
        <AppIcon name="arrow-up-right" :size="15" />
      </RouterLink>
    </div>
  </article>
</template>
