<template>
  <span v-if="info" class="source-badge" :class="`pf-${platform}`" :title="title">
    <span class="dot" aria-hidden="true"></span>{{ label }}
  </span>
</template>

<script setup>
import { computed } from 'vue'
import { PLATFORMS } from '../utils/sources'

// Which site a link or project comes from: YouTube, Twitch or Kick.
// `kind` ('vod' | 'clip' | 'video') adds a word after the name.
const props = defineProps({
  platform: { type: String, default: '' },
  kind: { type: String, default: '' },
})

const info = computed(() => PLATFORMS[props.platform] || null)
const KINDS = { vod: 'VOD', clip: 'clip' }
const label = computed(() => {
  if (!info.value) return ''
  const k = KINDS[props.kind]
  return k && props.platform !== 'youtube' ? `${info.value.label} ${k}` : info.value.label
})
const title = computed(() => `Source: ${label.value}`)
</script>

<style scoped>
.source-badge {
  --pf: var(--ink-soft);
  display: inline-flex; align-items: center; gap: 6px; height: 24px; padding: 0 10px;
  border-radius: var(--radius-pill); border: 1px solid var(--border);
  background: var(--surface-2); color: var(--ink); font-size: 12px; font-weight: 600; white-space: nowrap;
}
.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--pf); flex-shrink: 0; }
.pf-youtube { --pf: #FF3B30; }
.pf-twitch { --pf: #9146FF; }
.pf-kick { --pf: #3DDC0B; }
.pf-upload, .pf-other { --pf: var(--ink-faint); }
</style>
