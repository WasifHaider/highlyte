<template>
  <div class="transcript">
    <p class="tp-hint faint">Click a word in the clip to jump there. Click one before or after it to start or end the clip on it.</p>
    <div ref="scroller" class="tp-lines">
      <p v-for="line in lines" :key="line.from" class="tp-line" :class="{ inside: line.inside, outside: !line.inside }">
        <span class="tp-time tabular">{{ clock(line.start) }}</span>
        <span class="tp-words">
          <button
            v-for="(w, i) in line.words"
            :key="i"
            type="button"
            class="tp-word"
            :class="{ in: isIn(w), active: line.from + i === activeIndex, key: (w.emphasis === 2) }"
            :title="titleFor(w)"
            :disabled="disabled && !isIn(w)"
            :data-active="line.from + i === activeIndex ? '1' : null"
            @click="onWord(w)"
          >{{ w.text }}</button>
        </span>
      </p>
    </div>
  </div>
</template>

<script setup>
// The editor's left column: the clip's spare video as text. Words in the
// clip are bright and follow playback; the words around it are dim, and a
// click on one moves the clip's start or end to it (snapped like a drag).
import { computed, nextTick, ref, watch } from 'vue'
import { FPS } from '@renderer/constants'
import { clampBounds, snapToWord } from '@renderer/lib/trim'
import { canTrim } from '@renderer/lib/trim'
import { useJobStore } from '../stores/jobStore'

const props = defineProps({
  clip: { type: Object, required: true },
  frame: { type: Number, default: null },
})
const emit = defineEmits(['seek'])
const jobStore = useJobStore()

const words = computed(() => props.clip.spec.words || [])
const v2 = computed(() => props.clip.spec.version === 2)
const start = computed(() => (v2.value ? props.clip.spec.start : 0))
const end = computed(() => (v2.value ? props.clip.spec.end : Infinity))
const disabled = computed(() => !!props.clip.pendingAction || !canTrim(props.clip.spec))
const isIn = (w) => (w.start + w.end) / 2 >= start.value && (w.start + w.end) / 2 <= end.value

const ENDS = /[.?!]["')\]]?$/
const lines = computed(() => {
  const out = []
  let cur = null
  words.value.forEach((w, i) => {
    const inside = isIn(w)
    if (!cur || cur.inside !== inside || cur.words.length >= 14) {
      cur = { from: i, start: w.start - start.value, inside, words: [] }
      out.push(cur)
    }
    cur.words.push(w)
    if (ENDS.test(w.text)) cur = null
  })
  return out
})

const activeIndex = computed(() => {
  if (props.frame == null) return -1
  const t = start.value + props.frame / FPS
  return words.value.findIndex(w => w.start <= t && t < w.end + 0.05)
})

function clock(s) {
  const sign = s < 0 ? '−' : ''
  const a = Math.abs(s)
  return `${sign}${Math.floor(a / 60)}:${String(Math.floor(a % 60)).padStart(2, '0')}`
}
function titleFor(w) {
  if (isIn(w)) return 'Jump here'
  return w.start < start.value ? 'Start the clip here' : 'End the clip here'
}
function onWord(w) {
  if (isIn(w)) {
    emit('seek', Math.max(0, Math.round((w.start - start.value) * FPS)))
    return
  }
  if (disabled.value) return
  const spec = props.clip.spec
  const edge = w.start < start.value ? 'start' : 'end'
  const t = snapToWord(words.value, edge, edge === 'start' ? w.start : w.end)
  jobStore.updateBounds(props.clip.id, clampBounds(spec, edge, { start: spec.start, end: spec.end, [edge]: t }, jobStore.job?.lengthLimits))
}

// Keep the playing word in view.
const scroller = ref(null)
watch(activeIndex, async (i) => {
  if (i < 0) return
  await nextTick()
  const el = scroller.value?.querySelector('[data-active="1"]')
  if (!el) return
  const box = scroller.value.getBoundingClientRect()
  const r = el.getBoundingClientRect()
  if (r.top < box.top + 24 || r.bottom > box.bottom - 24) scrollWithin(el, 'center', 'smooth')
})
// Scrolls only the transcript's own box (scrollIntoView would also scroll
// the editor around it on small screens).
function scrollWithin(el, where, behavior = 'auto') {
  const box = scroller.value
  if (!box) return
  const top = el.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop
  box.scrollTo({ top: where === 'center' ? top - box.clientHeight / 2 : top - 8, behavior })
}
// Open on the clip, not on the spare video before it.
watch(() => props.clip.id, async () => {
  await nextTick()
  const first = scroller.value?.querySelector('.tp-line.inside')
  if (first) scrollWithin(first, 'start')
}, { immediate: true })
</script>

<style scoped>
.transcript { display: flex; flex-direction: column; gap: 8px; min-height: 0; flex: 1; }
.tp-hint { margin: 0; font-size: 12px; }
.tp-lines { overflow-y: auto; min-height: 0; flex: 1; padding-right: 4px; }
.tp-line { display: flex; gap: 10px; margin: 0 0 8px; line-height: 1.55; font-size: 13.5px; }
.tp-time { flex-shrink: 0; width: 38px; font-size: 11px; color: var(--ink-faint); padding-top: 3px; }
.tp-words { display: flex; flex-wrap: wrap; gap: 0 3px; }
.tp-word {
  border: none; background: none; padding: 0 2px; border-radius: 4px; cursor: pointer;
  font: inherit; color: var(--ink-faint); transition: background var(--ease), color var(--ease);
}
.tp-word.in { color: var(--ink); }
.tp-word.key { color: var(--accent-text); font-weight: 600; }
.tp-word:hover:not(:disabled) { background: var(--accent-soft); color: var(--ink); }
.tp-word.active { background: var(--accent); color: var(--on-accent); }
.tp-word:disabled { cursor: default; }
.tp-line.outside { opacity: .75; }
</style>
