<template>
  <div class="trim-editor" @keydown="onKeydown">
    <div v-if="!trimmable" class="note">Re-run the video to trim this clip.</div>
    <template v-else>
      <div class="trim-header">
        <span class="trim-title">TRIM</span>
        <span class="trim-header-right">
          <span class="trim-length tabular" :class="{ bad: lengthBad }">{{ lengthLabel }}</span>
          <button type="button" class="link-btn" :disabled="disabled || !history.length" title="Undo trim (Ctrl+Z)" @click="undo">Undo</button>
          <button type="button" class="link-btn" :disabled="disabled || !future.length" title="Redo trim (Ctrl+Shift+Z)" @click="redo">Redo</button>
          <button v-if="clip.boundsEdited" type="button" class="link-btn" :disabled="disabled" @click="reset">Reset</button>
        </span>
      </div>

      <!-- The whole spare video; the clip is the lit part between the handles. -->
      <div
        ref="track"
        class="track"
        :class="{ dragging: !!drag }"
        role="group"
        aria-label="Clip start and end. Drag a handle; hold Alt to move it off the word edges."
        @pointermove="onPointerMove"
        @pointerup="onPointerUp"
        @pointercancel="onPointerUp"
      >
        <svg class="wave" :viewBox="`0 0 ${bars.length} 100`" preserveAspectRatio="none" aria-hidden="true">
          <rect v-for="(h, i) in bars" :key="i" :x="i + 0.15" :y="50 - h / 2" width="0.7" :height="Math.max(2, h)"
            :class="{ on: barOn(i) }" />
        </svg>
        <div class="words" aria-hidden="true">
          <span v-for="(w, i) in words" :key="i" class="tick" :class="{ on: w.start >= draft.start && w.end <= draft.end }"
            :style="{ left: pct(w.start), width: pct(w.end - w.start) }" :title="w.text"></span>
        </div>
        <div class="shade left" :style="{ width: pct(draft.start) }"></div>
        <div class="shade right" :style="{ left: pct(draft.end) }"></div>
        <div v-if="playheadT != null" class="playhead" :style="{ left: pct(playheadT) }"></div>
        <button
          v-for="edge in ['start', 'end']"
          :key="edge"
          type="button"
          class="handle"
          :class="edge"
          :style="{ left: pct(draft[edge]) }"
          :disabled="disabled"
          :aria-label="edge === 'start' ? 'Clip start' : 'Clip end'"
          :aria-valuetext="`${draft[edge].toFixed(2)} s`"
          @pointerdown="onPointerDown($event, edge)"
          @keydown.left.prevent="applyMove(nudge(cur, edge, $event.shiftKey ? -NUDGE_S : -FRAME_S, limits))"
          @keydown.right.prevent="applyMove(nudge(cur, edge, $event.shiftKey ? NUDGE_S : FRAME_S, limits))"
        ></button>
      </div>
      <div class="edge-words faint">
        <span>“{{ firstWords }}”</span>
        <span>“{{ lastWords }}”</span>
      </div>

      <div class="trim-row" v-for="edge in ['start', 'end']" :key="edge">
        <span class="trim-label">{{ edge === 'start' ? 'Start' : 'End' }}</span>
        <button class="tbtn" :disabled="disabled || !moves[edge].sb.ok" :title="moves[edge].sb.ok ? 'Back one sentence' : moves[edge].sb.reason" @click="applyMove(moves[edge].sb)">◀ Sent.</button>
        <button class="tbtn" :disabled="disabled || !moves[edge].hb.ok" :title="moves[edge].hb.reason || ''" @click="applyMove(moves[edge].hb)">−0.5</button>
        <button class="tbtn" :disabled="disabled || !moves[edge].fb.ok" :title="moves[edge].fb.reason || 'One frame back'" @click="applyMove(moves[edge].fb)">−1f</button>
        <button class="tbtn" :disabled="disabled || !moves[edge].ff.ok" :title="moves[edge].ff.reason || 'One frame on'" @click="applyMove(moves[edge].ff)">+1f</button>
        <button class="tbtn" :disabled="disabled || !moves[edge].hf.ok" :title="moves[edge].hf.reason || ''" @click="applyMove(moves[edge].hf)">+0.5</button>
        <button class="tbtn" :disabled="disabled || !moves[edge].sf.ok" :title="moves[edge].sf.ok ? 'On one sentence' : moves[edge].sf.reason" @click="applyMove(moves[edge].sf)">Sent. ▶</button>
        <button class="tbtn loop" :class="{ active: loopEdge === edge }" :aria-pressed="loopEdge === edge"
          :title="edge === 'start' ? 'Play the first 3 s on repeat' : 'Play the last 3 s on repeat'"
          @click="toggleLoop(edge)">⟲ {{ edge === 'start' ? 'First' : 'Last' }} 3 s</button>
      </div>

      <ul v-if="warnings.length" class="warnings" role="status">
        <li v-for="(w, i) in warnings" :key="i" :class="w.level">{{ w.text }}</li>
      </ul>
      <div v-else-if="limits" class="ok faint">Fits this project ({{ limits.min }}–{{ limits.max }} s).</div>
    </template>
  </div>
</template>

<script setup>
// The trim editor: a waveform of the clip's spare video with word-snapped
// handles. Dragging previews live (the Player gets the draft bounds and is
// seeked, never remounted); letting go saves through jobStore.updateBounds
// (debounced there). Undo/redo is per clip for this session.
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { FPS } from '@renderer/constants'
import { fileDuration } from '@renderer/lib/timeline'
import { canTrim, clampBounds, edgeWarnings, nudge, sentence, snapToWord, wordsIn, NUDGE_S } from '@renderer/lib/trim'
import { useJobStore } from '../stores/jobStore'

const props = defineProps({
  clip: { type: Object, required: true },
  // The job's campaign/preset length range ({min, max}); warnings only.
  limits: { type: Object, default: null },
  // The preview's current frame, for the playhead.
  frame: { type: Number, default: null },
})
// draft: bounds while dragging (null when none); seek: a clip frame to show;
// loop: {inFrame, outFrame} or null.
const emit = defineEmits(['draft', 'seek', 'loop'])

const FRAME_S = 1 / FPS
const LOOP_S = 3
const jobStore = useJobStore()

const trimmable = computed(() => canTrim(props.clip.spec))
const disabled = computed(() => !!props.clip.pendingAction)
const words = computed(() => props.clip.spec.words || [])
const file = computed(() => fileDuration(props.clip.spec) || props.clip.spec.end)

const saved = computed(() => ({ start: props.clip.spec.start, end: props.clip.spec.end }))
const dragBounds = ref(null)
const draft = computed(() => dragBounds.value || saved.value)
const cur = computed(() => ({ ...props.clip.spec, ...draft.value }))

const pct = (t) => `${Math.max(0, Math.min(100, (t / file.value) * 100))}%`

// Waveform: the cut file's peaks (20 a second) folded into ~240 bars; clips
// prepared before peaks existed show how dense the words are instead.
const BARS = 240
const bars = computed(() => {
  const peaks = props.clip.spec.peaks || []
  const out = new Array(BARS).fill(0)
  if (peaks.length) {
    const per = peaks.length / BARS
    for (let i = 0; i < BARS; i++) {
      let m = 0
      for (let j = Math.floor(i * per); j < Math.max(Math.floor(i * per) + 1, Math.floor((i + 1) * per)); j++) m = Math.max(m, peaks[j] || 0)
      out[i] = m * 0.9
    }
    return out
  }
  const step = file.value / BARS
  for (const w of words.value) {
    for (let i = Math.floor(w.start / step); i <= Math.min(BARS - 1, Math.floor(w.end / step)); i++) out[i] = 55
  }
  return out
})
const barOn = (i) => {
  const t = ((i + 0.5) / BARS) * file.value
  return t >= draft.value.start && t <= draft.value.end
}

const playheadT = computed(() => (props.frame == null || dragBounds.value ? null : saved.value.start + props.frame / FPS))

const inside = computed(() => wordsIn(words.value, draft.value))
const firstWords = computed(() => inside.value.slice(0, 4).map(w => w.text).join(' ') || '…')
const lastWords = computed(() => inside.value.slice(-4).map(w => w.text).join(' ') || '…')
const length = computed(() => draft.value.end - draft.value.start)
const lengthLabel = computed(() => `${length.value.toFixed(1)} s`)
const warnings = computed(() => edgeWarnings(words.value, draft.value, props.limits))
const lengthBad = computed(() => warnings.value.some(w => w.edge === 'length'))

const moves = computed(() => {
  const s = cur.value
  const m = (edge) => ({
    sb: sentence(s, edge, -1, props.limits), sf: sentence(s, edge, 1, props.limits),
    hb: nudge(s, edge, -NUDGE_S, props.limits), hf: nudge(s, edge, NUDGE_S, props.limits),
    fb: nudge(s, edge, -FRAME_S, props.limits), ff: nudge(s, edge, FRAME_S, props.limits),
  })
  return { start: m('start'), end: m('end') }
})

// ---- undo / redo ----
const history = ref([])
const future = ref([])
watch(() => props.clip.id, () => { history.value = []; future.value = []; dragBounds.value = null; loopEdge.value = null })

function commit(bounds, { record = true } = {}) {
  const before = saved.value
  if (Math.abs(bounds.start - before.start) < 1e-4 && Math.abs(bounds.end - before.end) < 1e-4) return
  if (record) { history.value.push(before); future.value = [] }
  jobStore.updateBounds(props.clip.id, bounds)
}
function applyMove(move) {
  if (!move.ok || disabled.value) return
  commit(move.bounds)
}
function undo() {
  const prev = history.value.pop()
  if (!prev) return
  future.value.push(saved.value)
  commit(prev, { record: false })
}
function redo() {
  const next = future.value.pop()
  if (!next) return
  history.value.push(saved.value)
  commit(next, { record: false })
}
function reset() {
  history.value.push(saved.value)
  future.value = []
  jobStore.resetBounds(props.clip.id)
}
function onKeydown(e) {
  if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== 'z') return
  e.preventDefault()
  if (e.shiftKey) redo(); else undo()
}

// ---- dragging ----
const track = ref(null)
const drag = ref(null) // { edge, pointerId }
let raf = null
let pending = null

function timeAt(clientX) {
  const r = track.value.getBoundingClientRect()
  return Math.max(0, Math.min(1, (clientX - r.left) / r.width)) * file.value
}
function onPointerDown(e, edge) {
  if (disabled.value) return
  e.preventDefault()
  e.currentTarget.setPointerCapture?.(e.pointerId)
  drag.value = { edge, pointerId: e.pointerId }
  dragBounds.value = { ...saved.value }
  setLoop(null)
}
function onPointerMove(e) {
  if (!drag.value) return
  const { edge } = drag.value
  const t = snapToWord(words.value, edge, timeAt(e.clientX), e.altKey)
  pending = clampBounds(props.clip.spec, edge, { ...dragBounds.value, [edge]: t }, props.limits)
  if (raf == null) raf = requestAnimationFrame(flush)
}
function flush() {
  raf = null
  if (!pending || !drag.value) return
  dragBounds.value = pending
  pending = null
  emit('draft', dragBounds.value)
  // Show the frame at the handle: the clip's first frame, or its last.
  const frames = Math.max(1, Math.round((dragBounds.value.end - dragBounds.value.start) * FPS))
  emit('seek', drag.value.edge === 'start' ? 0 : frames - 1)
}
function onPointerUp() {
  if (!drag.value) return
  if (raf != null) { cancelAnimationFrame(raf); raf = null; flush() }
  const bounds = dragBounds.value
  drag.value = null
  dragBounds.value = null
  emit('draft', null)
  if (bounds) commit(bounds)
}
onBeforeUnmount(() => { if (raf != null) cancelAnimationFrame(raf); emit('draft', null); emit('loop', null) })

// ---- loop the first / last 3 s ----
const loopEdge = ref(null)
function setLoop(edge) {
  loopEdge.value = edge
  if (!edge) { emit('loop', null); return }
  const frames = Math.max(1, Math.round(length.value * FPS))
  const span = Math.min(frames - 1, LOOP_S * FPS)
  emit('loop', edge === 'start' ? { inFrame: 0, outFrame: span } : { inFrame: frames - 1 - span, outFrame: frames - 1 })
}
function toggleLoop(edge) { setLoop(loopEdge.value === edge ? null : edge) }
// Keep the loop on the clip's edge as the trim moves.
watch(saved, () => { if (loopEdge.value) setLoop(loopEdge.value) })
</script>

<style scoped>
.trim-editor { display: flex; flex-direction: column; gap: 8px; }
.trim-header { display: flex; align-items: center; justify-content: space-between; }
.trim-title { font-size: 11px; font-weight: 500; letter-spacing: .05em; text-transform: uppercase; color: var(--ink-soft); }
.trim-header-right { display: flex; align-items: center; gap: 10px; }
.trim-length { font-size: 12px; color: var(--ink); }
.trim-length.bad { color: var(--danger); font-weight: 600; }
.link-btn { font: 600 12px var(--font-sans); color: var(--accent); cursor: pointer; background: none; border: none; padding: 0; }
.link-btn:disabled { opacity: .4; cursor: default; }
.track {
  position: relative; height: 64px; border-radius: 8px; background: var(--surface-2, rgba(127,127,127,.08));
  overflow: hidden; touch-action: none; user-select: none;
}
.wave { position: absolute; inset: 6px 0 16px; width: 100%; height: calc(100% - 22px); }
.wave rect { fill: var(--ink-faint); opacity: .45; }
.wave rect.on { fill: var(--accent); opacity: .9; }
.words { position: absolute; left: 0; right: 0; bottom: 4px; height: 6px; }
.tick { position: absolute; top: 0; height: 100%; min-width: 1px; background: var(--ink-faint); opacity: .35; border-radius: 1px; }
.tick.on { background: var(--accent); opacity: .8; }
.shade { position: absolute; top: 0; bottom: 0; background: rgba(0,0,0,.28); pointer-events: none; }
.shade.left { left: 0; }
.shade.right { right: 0; }
.playhead { position: absolute; top: 0; bottom: 0; width: 2px; margin-left: -1px; background: #fff; box-shadow: 0 0 0 1px rgba(0,0,0,.3); pointer-events: none; }
.handle {
  position: absolute; top: 0; bottom: 0; width: 14px; margin-left: -7px; padding: 0; border: none; cursor: ew-resize;
  background: transparent; z-index: 2;
}
.handle::before {
  content: ''; position: absolute; top: 0; bottom: 0; left: 5px; width: 4px; border-radius: 2px; background: var(--accent);
}
.handle::after {
  content: ''; position: absolute; top: 50%; left: 1px; width: 12px; height: 22px; margin-top: -11px; border-radius: 4px;
  background: var(--accent); box-shadow: 0 1px 3px rgba(0,0,0,.3);
}
.handle:focus-visible::after { outline: 2px solid var(--ink); outline-offset: 1px; }
.handle:disabled { cursor: default; opacity: .5; }
.edge-words { display: flex; justify-content: space-between; gap: 12px; font-size: 11.5px; }
.edge-words span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 48%; }
.trim-row { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.trim-label { font-size: 11.5px; color: var(--ink-faint); width: 34px; flex-shrink: 0; }
.tbtn {
  font: 500 11.5px var(--font-sans); padding: 4px 8px; border-radius: 999px; cursor: pointer;
  border: 1px solid var(--border); background: transparent; color: var(--ink);
}
.tbtn:hover:not(:disabled) { border-color: var(--accent); }
.tbtn:disabled { opacity: .4; cursor: default; }
.tbtn.loop.active { background: var(--accent); border-color: var(--accent); color: var(--on-accent); }
.warnings { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
.warnings li { padding: 6px 8px; border-radius: 6px; background: rgba(245, 158, 11, .12); color: var(--ink); }
.warnings li.error { background: rgba(180, 35, 24, .12); color: var(--danger); }
.ok { font-size: 12px; }
.note { font-size: 12px; color: var(--ink-faint); }
</style>
