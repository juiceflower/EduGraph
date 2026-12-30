<script setup lang="ts">
export type IconName =
  | 'home'
  | 'school'
  | 'major'
  | 'scores'
  | 'sparkles'
  | 'map'
  | 'graph'
  | 'fractional'
  | 'search'
  | 'command'
  | 'sun'
  | 'moon'
  | 'user'
  | 'heart'
  | 'heart-filled'
  | 'arrow-up-right'
  | 'arrow-right'
  | 'arrow-left'
  | 'shield-check'
  | 'brain'
  | 'tool'
  | 'sliders'
  | 'copy'
  | 'check'
  | 'trash'
  | 'x'
  | 'refresh'
  | 'activity'
  | 'clock'
  | 'layers'
  | 'chevron-down'
  | 'logout'
  | 'compass'
  | 'send'
  | 'database'
  | 'history'

withDefaults(defineProps<{ name: IconName; size?: number; strokeWidth?: number }>(), {
  size: 16,
  strokeWidth: 1.75,
})
</script>

<template>
  <svg
    class="app-icon"
    :width="size"
    :height="size"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    :stroke-width="strokeWidth"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
  >
    <template v-if="name === 'home'">
      <path d="M3 10.5L12 3l9 7.5" />
      <path d="M5.5 9.5V20a1 1 0 0 0 1 1h11a1 1 0 0 0 1-1V9.5" />
      <path d="M9.5 21v-6.5h5V21" />
    </template>
    <template v-else-if="name === 'school'">
      <path d="M2 10l10-5 10 5-10 5-10-5Z" />
      <path d="M6 12v5c0 1.5 2.7 3 6 3s6-1.5 6-3v-5" />
      <path d="M22 10v6" />
    </template>
    <template v-else-if="name === 'major'">
      <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
      <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2Z" />
      <path d="M9 7h7M9 11h5" />
    </template>
    <template v-else-if="name === 'scores'">
      <path d="M3 3v18h18" />
      <path d="m7 15 4-4 3 3 6-7" />
      <path d="M16 7h4v4" />
    </template>
    <template v-else-if="name === 'sparkles'">
      <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3Z" />
      <path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8L19 16Z" />
    </template>
    <template v-else-if="name === 'map'">
      <path d="M9 4 3 6.5v13L9 17l6 2.5 6-2.5v-13L15 6.5 9 4Z" />
      <path d="M9 4v13M15 6.5v13" />
    </template>
    <template v-else-if="name === 'graph'">
      <circle cx="12" cy="5" r="2.5" />
      <circle cx="5" cy="18" r="2.5" />
      <circle cx="19" cy="18" r="2.5" />
      <path d="M10.7 7.2 6.3 15.8M13.3 7.2l4.4 8.6M7.5 18h9" />
    </template>
    <template v-else-if="name === 'fractional'">
      <path d="M4 20h16" />
      <rect x="5" y="12" width="3" height="8" rx="1" />
      <rect x="10.5" y="7" width="3" height="13" rx="1" />
      <rect x="16" y="4" width="3" height="16" rx="1" />
    </template>
    <template v-else-if="name === 'search'">
      <circle cx="11" cy="11" r="7" />
      <path d="m20 20-3.8-3.8" />
    </template>
    <template v-else-if="name === 'command'">
      <path d="M15 6v12a3 3 0 1 0 3-3H6a3 3 0 1 0 3 3V6a3 3 0 1 0-3 3h12a3 3 0 1 0-3-3Z" />
    </template>
    <template v-else-if="name === 'sun'">
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2.5M12 19.5V22M4.9 4.9l1.8 1.8M17.3 17.3l1.8 1.8M2 12h2.5M19.5 12H22M4.9 19.1l1.8-1.8M17.3 6.7l1.8-1.8" />
    </template>
    <template v-else-if="name === 'moon'">
      <path d="M20.5 14.5A8.5 8.5 0 1 1 9.5 3.5a6.8 6.8 0 0 0 11 11Z" />
    </template>
    <template v-else-if="name === 'user'">
      <circle cx="12" cy="8" r="4" />
      <path d="M4 20a8 8 0 0 1 16 0" />
    </template>
    <template v-else-if="name === 'heart'">
      <path d="M12 20.5s-7-4.5-9-8.8C1.5 8.4 3.5 5 7 5c2.1 0 3.7 1.1 5 2.8C13.3 6.1 14.9 5 17 5c3.5 0 5.5 3.4 4 6.7-2 4.3-9 8.8-9 8.8Z" />
    </template>
    <template v-else-if="name === 'heart-filled'">
      <path
        fill="currentColor"
        d="M12 20.5s-7-4.5-9-8.8C1.5 8.4 3.5 5 7 5c2.1 0 3.7 1.1 5 2.8C13.3 6.1 14.9 5 17 5c3.5 0 5.5 3.4 4 6.7-2 4.3-9 8.8-9 8.8Z"
      />
    </template>
    <template v-else-if="name === 'arrow-up-right'">
      <path d="M7 17 17 7M9 7h8v8" />
    </template>
    <template v-else-if="name === 'arrow-right'">
      <path d="M5 12h14M13 6l6 6-6 6" />
    </template>
    <template v-else-if="name === 'arrow-left'">
      <path d="M19 12H5M11 6l-6 6 6 6" />
    </template>
    <template v-else-if="name === 'shield-check'">
      <path d="M12 2.5 4.5 5.5v6c0 5.1 3.3 8.8 7.5 10 4.2-1.2 7.5-4.9 7.5-10v-6L12 2.5Z" />
      <path d="m9 12 2 2 4.5-4.5" />
    </template>
    <template v-else-if="name === 'brain'">
      <path d="M9.5 4.5a3 3 0 0 0-5.2 2A3.2 3.2 0 0 0 3 9.2a3.3 3.3 0 0 0 1.4 2.7A3.2 3.2 0 0 0 5.5 18a3 3 0 0 0 4 1.5V4.5Z" />
      <path d="M14.5 4.5a3 3 0 0 1 5.2 2A3.2 3.2 0 0 1 21 9.2a3.3 3.3 0 0 1-1.4 2.7 3.2 3.2 0 0 1-1.1 6.1 3 3 0 0 1-4 1.5V4.5Z" />
      <path d="M9.5 9h5M9.5 14h5" />
    </template>
    <template v-else-if="name === 'tool'">
      <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76Z" />
    </template>
    <template v-else-if="name === 'sliders'">
      <path d="M4 7h16M4 17h16" />
      <circle cx="9" cy="7" r="2.2" fill="var(--bg-surface)" />
      <circle cx="15" cy="17" r="2.2" fill="var(--bg-surface)" />
    </template>
    <template v-else-if="name === 'copy'">
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
    </template>
    <template v-else-if="name === 'check'">
      <path d="m5 12.5 4.5 4.5L19 7.5" />
    </template>
    <template v-else-if="name === 'trash'">
      <path d="M4 7h16M9 7V4h6v3M6 7l1 13a1.5 1.5 0 0 0 1.5 1.5h7A1.5 1.5 0 0 0 17 20l1-13" />
    </template>
    <template v-else-if="name === 'x'">
      <path d="M18 6 6 18M6 6l12 12" />
    </template>
    <template v-else-if="name === 'refresh'">
      <path d="M20 11a8 8 0 1 0 2 5.3" />
      <path d="M20 4v7h-7" />
    </template>
    <template v-else-if="name === 'activity'">
      <path d="M3 12h4l3-7 4 14 3-7h4" />
    </template>
    <template v-else-if="name === 'clock'">
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3.5 2" />
    </template>
    <template v-else-if="name === 'layers'">
      <path d="M12 3 2 8l10 5 10-5-10-5Z" />
      <path d="m2 13 10 5 10-5M2 18l10 5 10-5" />
    </template>
    <template v-else-if="name === 'chevron-down'">
      <path d="m6 9 6 6 6-6" />
    </template>
    <template v-else-if="name === 'logout'">
      <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
      <path d="m16 17 5-5-5-5M21 12H9" />
    </template>
    <template v-else-if="name === 'compass'">
      <circle cx="12" cy="12" r="9" />
      <polygon points="16.2 7.8 14 14 7.8 16.2 10 10 16.2 7.8" />
    </template>
    <template v-else-if="name === 'send'">
      <path d="M12 19V5M6 11l6-6 6 6" />
    </template>
    <template v-else-if="name === 'database'">
      <ellipse cx="12" cy="5.5" rx="7.5" ry="3" />
      <path d="M4.5 5.5v13c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-13" />
      <path d="M4.5 12c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3" />
    </template>
    <template v-else-if="name === 'history'">
      <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
      <path d="M3 3v5h5M12 7v5l3 2" />
    </template>
  </svg>
</template>
