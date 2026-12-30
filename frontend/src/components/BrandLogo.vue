<script setup lang="ts">
withDefaults(defineProps<{ size?: number; inverted?: boolean }>(), {
  size: 36,
  inverted: false,
})
</script>

<template>
  <span class="brand-logo-mark" :class="{ inverted }" :style="{ width: size + 'px', height: size + 'px' }" aria-hidden="true">
    <svg :width="Math.round(size * 0.62)" :height="Math.round(size * 0.62)" viewBox="0 0 24 24" fill="none">
      <!-- 三跳知识图谱几何拓扑标识（高校 · 专业 · 知识网络） -->
      <path
        d="M6.5 16.5L12 6.2L18 11.4L12.6 18.2L6.5 16.5Z"
        stroke="currentColor"
        stroke-opacity="0.45"
        stroke-width="1.5"
        stroke-linejoin="round"
      />
      <path
        d="M12 6.2L12.6 18.2M6.5 16.5L18 11.4"
        stroke="currentColor"
        stroke-width="1.65"
        stroke-linecap="round"
      />
      <circle cx="12" cy="6.2" r="2.7" class="logo-node-accent" />
      <circle cx="6.5" cy="16.5" r="2.3" fill="currentColor" />
      <circle cx="18" cy="11.4" r="2.3" fill="currentColor" />
      <circle cx="12.6" cy="18.2" r="1.8" fill="currentColor" fill-opacity="0.72" />
    </svg>
  </span>
</template>

<style scoped>
.brand-logo-mark {
  display: inline-grid;
  place-items: center;
  border-radius: 10px;
  background: #18181b;
  color: #f8fafc;
  flex-shrink: 0;
  box-shadow: 0 4px 12px -4px rgba(15, 23, 42, 0.35), inset 0 1px 0 rgba(255, 255, 255, 0.12);
}

.brand-logo-mark .logo-node-accent {
  fill: #e47d59;
}

.brand-logo-mark.inverted {
  background: rgba(255, 255, 255, 0.1);
  border: 1px solid rgba(255, 255, 255, 0.16);
  color: #ffffff;
  box-shadow: none;
}

html.dark .brand-logo-mark {
  background: #1f2430;
  border: 1px solid rgba(255, 255, 255, 0.12);
  color: #f1f5f9;
  box-shadow: 0 4px 14px -4px rgba(0, 0, 0, 0.55);
}

html.dark .brand-logo-mark .logo-node-accent {
  fill: #6e9bff;
}
</style>
