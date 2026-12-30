<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { data, type Entity, type Page } from '../api'
import AppIcon from '../components/AppIcon.vue'
import EntityCard from '../components/EntityCard.vue'
import FavoriteButton from '../components/FavoriteButton.vue'

const route = useRoute()
const router = useRouter()
const item = ref<Entity | null>(null)
const related = ref<Entity[]>([])
const error = ref('')
const busy = ref(false)
const expanded = ref(false)
const next = ref<string | null>(null)
const total = ref<number | null>(null)
const majorQuery = ref('')
const relatedBusy = ref(false)

const school = computed(() => item.value?.type === 'University')
const backTo = computed(() => {
  const previous = String(router.options.history.state.back || '')
  const prefix = school.value ? '/universities' : '/majors'
  return previous === prefix || previous.startsWith(prefix + '?') ? previous : prefix
})

async function loadMajors(append = false) {
  if (!item.value) return
  relatedBusy.value = true
  try {
    const owner = item.value.entity_id
    const r = await data<Page>(school.value ? '/majors' : '/universities', {
      ...(school.value ? { kind: 'MajorOffering', university_id: owner } : { major_id: owner }),
      q: majorQuery.value,
      cursor: append ? next.value : undefined,
      limit: 12,
    })
    if (item.value?.entity_id !== owner) return
    related.value = append ? [...related.value, ...r.items] : r.items
    next.value = r.next_cursor
    total.value = r.total_count ?? null
  } finally {
    relatedBusy.value = false
  }
}

let generation = 0
watch(
  () => route.path,
  async () => {
    const current = ++generation
    busy.value = true
    error.value = ''
    expanded.value = false
    related.value = []
    next.value = null
    majorQuery.value = ''
    try {
      const type = route.path.startsWith('/universities') ? 'universities' : 'majors'
      const result = await data<Entity>(`/${type}/${route.params.id}`)
      if (current !== generation) return
      item.value = result
      await loadMajors()
    } catch {
      if (current === generation) {
        item.value = null
        error.value = '暂时无法加载此详情，请检查连接或返回目录重试。'
      }
    } finally {
      if (current === generation) busy.value = false
    }
  },
  { immediate: true },
)
</script>

<template>
  <section v-loading="busy">
    <RouterLink class="back-link" :to="backTo">
      <AppIcon name="arrow-left" :size="15" />
      <span>返回{{ school ? '高校' : '专业' }}目录</span>
    </RouterLink>

    <div v-if="error" class="empty-state">
      <span class="empty-state-icon"><AppIcon name="activity" :size="22" /></span>
      <h3>详情暂时无法加载</h3>
      <p>{{ error }}</p>
    </div>

    <template v-if="item">
      <div class="detail-hero">
        <div class="detail-hero-top">
          <span class="entity-emblem" :class="{ major: !school }">{{ item.name.slice(0, 2) }}</span>
          <div class="detail-hero-copy">
            <p class="eyebrow">
              <span class="eyebrow-dot"></span>
              {{ school ? 'UNIVERSITY PROFILE' : item.type === 'MajorOffering' ? 'MAJOR OFFERING' : 'MAJOR CONCEPT' }}
            </p>
            <h1>{{ item.name }}</h1>
            <div class="detail-meta">
              <span class="detail-meta-pill">
                <AppIcon name="compass" :size="13" />
                {{ item.city_name || item.province_name || '地区见关联高校' }}
              </span>
              <span v-if="item.degree" class="detail-meta-pill">{{ item.degree }}</span>
              <span v-if="item.duration" class="detail-meta-pill">{{ item.duration }}</span>
              <span v-for="tag in item.honor_tags" :key="tag" class="detail-meta-pill accent">{{ tag }}</span>
            </div>
          </div>
          <FavoriteButton :item="item" />
        </div>

        <div class="detail-next-steps">
          <RouterLink
            class="primary-button"
            :to="{ path: '/chat', query: { entity_id: item.entity_id, type: item.type, intent: 'profile' } }"
          >
            <AppIcon name="sparkles" :size="15" />
            <span>向 AI 助手深入了解{{ school ? '这所学校' : '这个专业' }}</span>
          </RouterLink>
          <RouterLink
            v-if="school"
            class="ghost-button"
            :to="{ path: '/scores', query: { university_id: item.entity_id } }"
          >
            <AppIcon name="scores" :size="15" />
            <span>查历年录取分数</span>
          </RouterLink>
          <RouterLink
            class="ghost-button"
            :to="{ path: '/graph', query: { id: item.entity_id, from: school ? 'universities' : 'majors' } }"
          >
            <AppIcon name="graph" :size="15" />
            <span>探索知识图谱关系</span>
          </RouterLink>
        </div>
      </div>

      <div class="detail-layout">
        <div>
          <div id="introduction" class="content-panel">
            <p class="eyebrow"><span class="eyebrow-dot"></span>AT A GLANCE</p>
            <h2>{{ school ? '学校历史简介与办学概况' : '专业介绍与培养说明' }}</h2>
            <p class="subtle-notice">以下为历史知识图谱档案，最新招生章程与培养方案请以学校官方发布为准。</p>
            <div class="detail-description" :class="{ expanded: expanded || !item.description || item.description.length <= 700 }">
              <p class="description">
                {{
                  item.description ||
                  (school
                    ? '此学校尚未提供可用简介。'
                    : '这是按名称、培养层次和学科分类整理的专业概念。不同高校的培养内容可能不同，请在下方关联高校中查看具体开设实例。')
                }}
              </p>
            </div>
            <el-button v-if="item.description && item.description.length > 700" text type="primary" @click="expanded = !expanded">
              {{ expanded ? '收起简介 ↑' : '展开完整简介 ↓' }}
            </el-button>

            <template v-if="item.career_info">
              <h2 style="margin-top: 24px">就业方向参考</h2>
              <p class="description">{{ item.career_info }}</p>
            </template>
          </div>

          <div id="related" class="content-panel">
            <div class="section-heading" style="margin-bottom: 10px">
              <div>
                <p class="eyebrow"><span class="eyebrow-dot"></span>KEEP EXPLORING</p>
                <h2>
                  {{ school ? '已导入的专业开设实例' : '关联开设高校' }}
                  <small v-if="total !== null && school" style="font-size: 14px; color: var(--green); margin-left: 8px">
                    {{ total }} 条
                  </small>
                </h2>
              </div>
            </div>
            <form class="related-search" @submit.prevent="loadMajors()">
              <el-input
                v-model="majorQuery"
                :placeholder="school ? '在这所学校中搜索专业名称' : '搜索开设该专业的高校'"
                aria-label="校内专业搜索"
                clearable
              />
              <el-button type="primary" native-type="submit">筛选</el-button>
            </form>
            <p class="subtle-notice">
              {{
                school
                  ? '仅展示已导入的校内专业开设记录；记录缺失不代表学校未开设。'
                  : '以下为当前图谱已导入的关联高校，不代表全国完整开设名单。'
              }}
            </p>
            <div v-loading="relatedBusy" class="card-grid detail-cards">
              <EntityCard v-for="e in related" :key="e.entity_id" :item="e" />
            </div>
            <el-empty v-if="!relatedBusy && !related.length" description="此范围暂无已导入记录，可返回目录继续探索" />
            <el-button v-if="next" class="load-more" :loading="relatedBusy" @click="loadMajors(true)">
              {{ school ? '加载更多专业 ↓' : '加载更多高校 ↓' }}
            </el-button>
            <RouterLink
              v-if="school"
              style="display: inline-block; margin-top: 16px; font-size: 13px; font-weight: 550"
              :to="{ path: '/majors', query: { kind: 'MajorOffering', university_id: item.entity_id } }"
            >
              在专业目录中查看该校全部已导入记录 ↗
            </RouterLink>
          </div>
        </div>

        <aside class="facts-sidebar content-panel">
          <p class="eyebrow"><span class="eyebrow-dot"></span>PROFILE DETAILS</p>
          <h2>档案基础信息</h2>
          <div class="fact-row">
            <span>{{ school ? '所在地' : '培养层次' }}</span>
            {{ school ? item.city_name || item.province_name || '暂无记录' : item.degree || '暂无记录' }}
          </div>
          <div class="fact-row">
            <span>{{ school ? '历史地址' : '学制' }}</span>
            {{ school ? item.address || '暂无记录' : item.duration || '请查看具体开设实例' }}
          </div>
          <div class="fact-row">
            <span>资料类型</span>
            {{ school ? '高校实体档案' : item.type === 'MajorOffering' ? '校内开设实例' : '通用专业概念' }}
          </div>
          <div class="fact-row">
            <span>数据时效</span>
            历史知识图谱快照
          </div>

          <RouterLink
            :to="{ path: '/graph', query: { id: item.entity_id, from: school ? 'universities' : 'majors' } }"
            class="ghost-button"
            style="width: 100%; margin-top: 16px"
          >
            <AppIcon name="graph" :size="15" />
            <span>在关系图谱中展开 ↗</span>
          </RouterLink>

          <details class="source-details">
            <summary>查看数据溯源标识</summary>
            <p>记录标识：{{ item.source_record_id || '派生专业概念' }}</p>
            <p>数据版本：{{ item.data_version }}</p>
            <p>此标识用于图谱与证据溯源，不代表教育部专业代码。</p>
          </details>
        </aside>
      </div>
    </template>
  </section>
</template>
