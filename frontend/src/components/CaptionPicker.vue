<template>
  <div class="caption-picker" role="radiogroup" :aria-label="label">
    <div v-for="group in groups" :key="group.id" class="cp-group">
      <div class="cp-group-label">{{ group.label }}</div>
      <div class="cp-chips">
        <button
          v-for="p in group.presets" :key="p.id" type="button" role="radio"
          class="cp-chip" :class="{ selected: p.id === current }" :aria-checked="p.id === current"
          :disabled="disabled" :title="p.label" @click="$emit('update:modelValue', p.id)"
        >
          <span class="cp-sample" aria-hidden="true">
            <span class="cp-wrap" :style="samples[p.id].wrap">
              <span :style="samples[p.id].text">nahi <span :style="samples[p.id].key">sakte</span></span>
            </span>
          </span>
          <span class="cp-name">{{ p.label }}</span>
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
// Grouped pill chips (LOUD / ON A BOX / CALM), each a small live sample of
// the style drawn from the same table the renderer uses
// (renderer/src/captions/presets.ts), in its real font.
import { computed, onMounted } from 'vue'
import { CAPTION_GROUPS, CAPTION_PRESETS, sampleCss } from '@renderer/captions/presets'
import { captionFamily, loadCaptionFont } from '@renderer/captions/captionFonts'

const props = defineProps({
  modelValue: { type: String, default: 'bold-pop' },
  accent: { type: String, default: '#FFD400' },
  disabled: { type: Boolean, default: false },
  label: { type: String, default: 'Caption style' },
})
defineEmits(['update:modelValue'])

// The hidden classic Pop shows as Bold pop, its successor.
const current = computed(() => (props.modelValue === 'pop' ? 'bold-pop' : props.modelValue))

const groups = CAPTION_GROUPS.map(g => ({
  ...g, presets: CAPTION_PRESETS.filter(p => p.group === g.id && !p.hidden),
}))

const samples = computed(() => Object.fromEntries(CAPTION_PRESETS.map(p => {
  const fam = p.font === 'brand' ? "'Montserrat', sans-serif" : captionFamily(p.font)
  const css = sampleCss(p, props.accent, 15, fam)
  if (p.key?.font) css.key.fontFamily = captionFamily(p.key.font)
  return [p.id, css]
})))

onMounted(() => {
  for (const p of CAPTION_PRESETS) {
    if (p.hidden) continue
    const font = p.font === 'brand' ? 'montserrat' : p.font
    loadCaptionFont(font, p.weight, false).catch(() => {})
    if (p.key?.font) loadCaptionFont(p.key.font, 400, false).catch(() => {})
  }
})

</script>

<style scoped>
.caption-picker { display: flex; flex-direction: column; gap: 12px; }
.cp-group-label { font-size: 10.5px; font-weight: 700; letter-spacing: .12em; color: var(--ink-faint); margin-bottom: 6px; }
.cp-chips { display: grid; grid-template-columns: repeat(auto-fill, minmax(92px, 1fr)); gap: 6px; }
.cp-chip {
  display: flex; flex-direction: column; align-items: stretch; gap: 4px; padding: 4px; border-radius: 12px;
  border: 1.5px solid var(--border); background: var(--surface); cursor: pointer; color: var(--ink);
  transition: border-color var(--ease), box-shadow var(--ease), transform 80ms ease-out;
}
.cp-chip:hover:not(:disabled) { border-color: var(--accent); }
.cp-chip.selected { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
.cp-chip:disabled { opacity: .55; cursor: not-allowed; }
.cp-sample {
  height: 44px; border-radius: 9px; display: flex; align-items: center; justify-content: center; overflow: hidden;
  background: radial-gradient(120% 120% at 30% 20%, #26403d 0%, #0f1b1a 60%, #070e0d 100%);
}
.cp-wrap { display: inline-block; max-width: 100%; }
.cp-name { font-size: 11.5px; font-weight: 600; text-align: center; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
</style>
