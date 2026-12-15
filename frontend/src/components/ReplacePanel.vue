<template>
  <Teleport to="body">
    <div class="rp-backdrop" @click.self="$emit('close')">
      <section class="rp" role="dialog" aria-modal="true" aria-labelledby="rp-title" @keydown.esc="$emit('close')">
        <header class="rp-head">
          <div>
            <h2 id="rp-title" class="rp-title">Replace this moment</h2>
            <p class="rp-sub faint">Pick another moment from the video. The clip keeps its caption style, layout and colours.</p>
          </div>
          <button ref="closeBtn" class="rp-close" aria-label="Close" @click="$emit('close')">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>
          </button>
        </header>

        <div v-if="loading" class="rp-list">
          <div v-for="i in 3" :key="i" class="rp-item skeleton" style="height: 92px"></div>
        </div>
        <div v-else-if="error" class="danger-note">{{ error }}</div>
        <div v-else-if="!items.length" class="rp-empty faint">
          No other saved moments fit this clip. {{ canFindNew ? 'Find a new take to look again.' : '' }}
        </div>
        <ol v-else class="rp-list">
          <li v-for="(a, i) in items" :key="`${a.start}-${a.end}`" class="rp-item" :class="{ open: previewing === i }">
            <div class="rp-meta">
              <span class="rp-time tabular">{{ a.startLabel }}</span>
              <span class="rp-dur tabular">{{ a.duration.toFixed(1) }} s</span>
              <span class="rp-score tabular" :title="'Ranker score, out of 10'">★ {{ a.score.toFixed(1) }}</span>
              <span v-if="a.tag" class="chip">{{ a.tag }}</span>
              <span v-if="a.weak" class="chip chip-warning">weak pick</span>
              <span v-if="outOfRange(a)" class="chip chip-warning">{{ outOfRange(a) }}</span>
            </div>
            <p v-if="a.reason" class="rp-reason">{{ a.reason }}</p>
            <p class="rp-text">“{{ a.text }}”</p>
            <div v-if="previewing === i && a.preview" class="rp-preview">
              <video v-if="a.preview.kind === 'clip'" ref="previewVideo" :src="`${clipDownloadUrl(a.preview.url)}#t=${a.preview.from},${a.preview.to}`"
                controls autoplay playsinline @timeupdate="stopAtEnd($event, a.preview)"></video>
              <iframe v-else :src="a.preview.url" title="Preview of this moment" allow="autoplay; encrypted-media"
                referrerpolicy="strict-origin-when-cross-origin" allowfullscreen></iframe>
            </div>
            <div class="rp-actions">
              <button v-if="a.preview" class="btn btn-secondary btn-sm" @click="previewing = previewing === i ? null : i">
                {{ previewing === i ? 'Hide preview' : 'Preview' }}
              </button>
              <button class="btn btn-primary btn-sm" :disabled="busy" @click="pick(a)">Use this moment</button>
            </div>
          </li>
        </ol>

        <footer class="rp-foot">
          <button class="btn btn-secondary btn-sm" :disabled="busy || !canFindNew"
            :title="canFindNew ? 'Ask the AI for a fresh moment (uses your Groq key)' : 'Finding a new take needs a Groq key. Add yours under Settings.'"
            @click="findNew">Find a new take</button>
          <button v-if="undoCount" class="btn btn-ghost btn-sm" :disabled="busy" @click="undo">
            Undo last replace{{ undoCount > 1 ? ` (${undoCount})` : '' }}
          </button>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<script setup>
// Replace moment: lists the saved runners-up this clip could become (best
// first, with their text, length, score, why the ranker liked them and a
// preview), plus "Find a new take" (a fresh AI pick) and Undo.
import { computed, nextTick, onMounted, ref } from 'vue'
import { useJobStore } from '../stores/jobStore'
import { apiErrorMessage, clipDownloadUrl } from '../services/highlyteApi'

const props = defineProps({ clip: { type: Object, required: true } })
const emit = defineEmits(['close'])
const jobStore = useJobStore()

const loading = ref(true)
const error = ref('')
const items = ref([])
const canFindNew = ref(false)
const fetchedUndo = ref(0)
const previewing = ref(null)
const busy = ref(false)
const closeBtn = ref(null)
const undoCount = computed(() => props.clip.undoCount ?? fetchedUndo.value)
const limits = computed(() => jobStore.job?.lengthLimits || null)

function outOfRange(a) {
  const l = limits.value
  if (!l) return ''
  if (a.duration < l.min) return `under ${l.min} s`
  if (a.duration > l.max) return `over ${l.max} s`
  return ''
}

function stopAtEnd(e, p) {
  if (e.target.currentTime >= p.to) e.target.pause()
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await jobStore.getAlternatives(props.clip.id)
    items.value = res.alternatives || []
    canFindNew.value = !!res.canFindNew
    fetchedUndo.value = res.undoCount || 0
  } catch (e) {
    error.value = apiErrorMessage(e, 'Could not load other moments.')
  } finally {
    loading.value = false
  }
}

async function pick(a) {
  busy.value = true
  try {
    if (await jobStore.replaceClip(props.clip.id, a)) emit('close')
    else error.value = props.clip.actionError || 'Could not replace this clip.'
  } finally {
    busy.value = false
  }
}
async function findNew() {
  busy.value = true
  try {
    await jobStore.regenerateClip(props.clip.id)
    if (!props.clip.actionError) emit('close')
    else error.value = props.clip.actionError
  } finally {
    busy.value = false
  }
}
async function undo() {
  busy.value = true
  try {
    if (await jobStore.undoClip(props.clip.id)) emit('close')
    else error.value = props.clip.actionError || 'Could not undo.'
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  load()
  nextTick(() => closeBtn.value?.focus())
})
</script>

<style scoped>
.rp-backdrop {
  position: fixed; inset: 0; z-index: 80; background: rgba(0,0,0,.5);
  display: flex; align-items: center; justify-content: center; padding: 16px;
}
.rp {
  width: min(620px, 100%); max-height: min(86vh, 900px); overflow-y: auto; border-radius: 14px;
  background: var(--surface); color: var(--ink); border: 1px solid var(--border);
  padding: 20px; display: flex; flex-direction: column; gap: 14px; box-shadow: 0 20px 60px rgba(0,0,0,.35);
}
.rp-head { display: flex; justify-content: space-between; gap: 12px; }
.rp-title { margin: 0; font-size: 16px; font-weight: 600; }
.rp-sub { margin: 4px 0 0; font-size: 12.5px; }
.rp-close { border: none; background: none; color: var(--ink-faint); cursor: pointer; padding: 2px; align-self: flex-start; }
.rp-close:hover { color: var(--ink); }
.rp-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; }
.rp-item { border: 1px solid var(--border); border-radius: 10px; padding: 12px; display: flex; flex-direction: column; gap: 6px; }
.rp-item.open { border-color: var(--accent); }
.rp-meta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 12px; }
.rp-time { font-weight: 600; }
.rp-dur, .rp-score { color: var(--ink-soft); }
.rp-reason { margin: 0; font-size: 12.5px; color: var(--ink-soft); }
.rp-text {
  margin: 0; font-size: 13px; line-height: 1.45;
  display: -webkit-box; -webkit-line-clamp: 3; line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden;
}
.rp-item.open .rp-text { -webkit-line-clamp: unset; line-clamp: unset; }
.rp-preview video, .rp-preview iframe { width: 100%; aspect-ratio: 16 / 9; border: 0; border-radius: 8px; background: #000; }
.rp-actions { display: flex; gap: 8px; justify-content: flex-end; }
.rp-empty { font-size: 13px; padding: 12px 0; }
.rp-foot { display: flex; gap: 8px; justify-content: space-between; border-top: 1px solid var(--border); padding-top: 12px; }
</style>
