<template>
  <section class="ranking card" aria-labelledby="rk-title">
    <header class="rk-head">
      <div class="rk-head-text">
        <h2 id="rk-title" class="section-title">Ranking video</h2>
        <p class="muted rk-sub">{{ themeLabel }} · counts down from #{{ entries.length }} to #1. Drag a moment to change its place.</p>
      </div>
      <span class="chip tabular" :class="lengthChip" :title="'Length with the intro, rank cards' + (settings.showOutro ? ' and outro' : '')">{{ fmtLength(totalS) }}</span>
    </header>

    <p v-if="settings.report?.note || noteFromJob" class="subtle-note">{{ settings.report?.note || noteFromJob }}</p>

    <div class="rk-body">
      <div class="rk-list-col">
        <label class="field">
          <span class="field-label">Title</span>
          <input class="input" :value="settings.title" maxlength="80" placeholder="Top 5 oops moments"
            @input="update({ title: $event.target.value })" />
        </label>

        <TransitionGroup tag="ol" name="rise" class="rk-list" aria-label="Countdown order">
          <li v-for="(e, i) in entries" :key="e.id" class="rk-row"
            :class="{ dragging: dragIndex === i, 'drop-before': dropIndex === i && dragIndex !== null && dragIndex > i, 'drop-after': dropIndex === i && dragIndex !== null && dragIndex < i }"
            draggable="true" @dragstart="onDragStart(i, $event)" @dragover.prevent="dropIndex = i" @drop.prevent="onDrop(i)" @dragend="onDragEnd">
            <span class="rk-grip" aria-hidden="true">
              <svg width="10" height="16" viewBox="0 0 10 16"><g fill="currentColor"><circle cx="2" cy="3" r="1.4"/><circle cx="8" cy="3" r="1.4"/><circle cx="2" cy="8" r="1.4"/><circle cx="8" cy="8" r="1.4"/><circle cx="2" cy="13" r="1.4"/><circle cx="8" cy="13" r="1.4"/></g></svg>
            </span>
            <span class="rk-rank tabular" :class="{ top: e.rank === 1 }">#{{ e.rank }}</span>
            <button type="button" class="rk-thumb" :title="'Edit moment #' + e.rank" @click="jobStore.openEditor(e.id)">
              <img v-if="e.clip.thumbUrl" :src="e.clip.thumbUrl" alt="" loading="lazy" />
            </button>
            <div class="rk-main">
              <input class="input rk-label" :value="e.label" maxlength="60" :placeholder="'Label for #' + e.rank"
                :aria-label="'Label for #' + e.rank" @input="update({ labels: { [e.id]: $event.target.value } })" />
              <p class="rk-meta faint tabular">
                <span>{{ fmtLength(e.length) }}</span>
                <span>· {{ fmtTime(e.clip.start) }} in the video</span>
                <span v-if="e.clip.pendingAction" class="rk-busy">· Swapping…</span>
                <span v-else-if="e.clip.reason" class="rk-reason" :title="e.clip.reason">· {{ e.clip.reason }}</span>
              </p>
            </div>
            <div class="rk-actions">
              <button type="button" class="btn btn-ghost btn-sm" :disabled="i === 0" :aria-label="'Move #' + e.rank + ' down the countdown'" title="Move earlier" @click="move(i, i - 1)">
                <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M6 2.5 2.5 6.5h7z" fill="currentColor"/></svg>
              </button>
              <button type="button" class="btn btn-ghost btn-sm" :disabled="i === entries.length - 1" :aria-label="'Move #' + e.rank + ' up the countdown'" title="Move later" @click="move(i, i + 1)">
                <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M6 9.5 2.5 5.5h7z" fill="currentColor"/></svg>
              </button>
              <button type="button" class="btn btn-secondary btn-sm" @click="jobStore.openEditor(e.id)">Edit</button>
              <button type="button" class="btn btn-ghost btn-sm" :disabled="entries.length <= 1" @click="remove(e.id)">Remove</button>
            </div>
          </li>
        </TransitionGroup>
        <p class="faint rk-help">Edit opens the full editor: trim, captions, layout, and Replace to swap in another moment.</p>

        <div v-if="leftOut.length" class="rk-left-out">
          <h3 class="field-label">Left out</h3>
          <ul>
            <li v-for="c in leftOut" :key="c.id" class="rk-out-row">
              <span class="rk-out-label">{{ labelOf(c) || 'Untitled moment' }}</span>
              <span class="faint tabular">{{ fmtLength(lengthOf(c)) }}</span>
              <button type="button" class="btn btn-secondary btn-sm" :disabled="entries.length >= maxEntries" @click="addBack(c.id)">Add back</button>
            </li>
          </ul>
        </div>
      </div>

      <div class="rk-side-col">
        <div class="rk-preview" :class="{ wide: settings.aspect === '16:9' }">
          <RankingPreview v-if="previewProps.entries.length" :ranking-props="previewProps" />
        </div>

        <div class="rk-settings">
          <div class="field">
            <span class="field-label" id="rk-shape">Shape</span>
            <div class="segmented" role="group" aria-labelledby="rk-shape">
              <button v-for="opt in SHAPES" :key="opt.value" type="button" :aria-pressed="settings.aspect === opt.value"
                @click="update({ aspect: opt.value })">{{ opt.label }}</button>
            </div>
          </div>
          <div class="field">
            <span class="field-label">Captions</span>
            <UiSelect :model-value="settings.captionPreset" :options="captionOptions" aria-label="Caption style"
              @update:model-value="v => update({ captionPreset: v })" />
          </div>
          <label class="rk-check"><input type="checkbox" :checked="settings.showIntro" @change="update({ showIntro: $event.target.checked })" /> Intro title card</label>
          <label class="rk-check"><input type="checkbox" :checked="settings.showLabels" @change="update({ showLabels: $event.target.checked })" /> Labels on each moment</label>
          <label class="rk-check"><input type="checkbox" :checked="settings.showOutro" @change="update({ showOutro: $event.target.checked })" /> Outro card</label>
          <input v-if="settings.showOutro" class="input" :value="settings.outroText" maxlength="80" aria-label="Outro text"
            @input="update({ outroText: $event.target.value })" />
        </div>

        <p v-if="tooLong" class="danger-note">The video would be {{ Math.round(totalS) }} s; the most is {{ maxTotalS }} s. Remove or trim a moment.</p>
        <p v-else-if="overShorts" class="warning-note">{{ Math.round(totalS) }} s is over {{ shortsWarnS }} s, the YouTube Shorts limit. Trim or remove a moment to post it as a Short.</p>

        <div class="rk-export">
          <p v-if="!jobStore.renderingEnabled" class="subtle-note">Exporting isn't set up on this server.</p>
          <button v-else type="button" class="btn btn-primary" :disabled="!canRender" @click="jobStore.renderRanking()">
            <BusyLabel :busy="rendering" idle="Export ranking video" busy-text="Exporting…" />
          </button>
          <div v-if="render && rendering" class="rk-progress" role="progressbar" :aria-valuenow="pct" aria-valuemin="0" aria-valuemax="100">
            <div class="rk-progress-bar" :style="{ width: pct + '%' }"></div>
          </div>
          <a v-if="render?.status === 'done' && render.downloadUrl" class="btn btn-secondary" :href="clipDownloadUrl(render.downloadUrl)">Download video</a>
          <p v-if="render?.status === 'error'" class="danger-note">{{ render.error || 'The export failed.' }}</p>
          <p v-if="jobStore.rankingError" class="danger-note">{{ jobStore.rankingError }}</p>
          <p class="faint rk-save tabular">{{ jobStore.rankingSaving ? 'Saving…' : jobStore.rankingDraft ? 'Unsaved changes' : 'Saved' }}</p>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup>
// The ranking video's editor: the countdown order (#N first, #1 last),
// each moment's label, the video's settings, a live preview of the whole
// video, and its export. Edits save through jobStore.updateRanking.
import { computed, ref } from 'vue'
import { useJobStore } from '../stores/jobStore'
import { clipDownloadUrl } from '../services/highlyteApi'
import { CAPTION_PRESETS } from '@renderer/captions/presets'
import { rankingSeconds, SHORTS_WARN_S } from '@renderer/lib/ranking'
import RankingPreview from './RankingPreview.vue'
import UiSelect from './ui/UiSelect.vue'
import BusyLabel from './ui/BusyLabel.vue'

const jobStore = useJobStore()

const THEMES = { oops: 'Oops / fails', funniest: 'Funniest', craziest: 'Craziest', satisfying: 'Most satisfying' }
const SHAPES = [{ value: '9:16', label: 'Vertical 9:16' }, { value: '16:9', label: 'Wide 16:9' }]
const ACCENT = '#FFD400'
const shortsWarnS = SHORTS_WARN_S

const settings = computed(() => jobStore.rankingSettings() || {})
const clipsById = computed(() => Object.fromEntries(jobStore.clips.map(c => [c.id, c])))
const order = computed(() => (settings.value.order || []).filter(id => clipsById.value[id]))
const maxEntries = computed(() => settings.value.maxEntries || 10)
const maxTotalS = computed(() => settings.value.maxTotalS || 300)
const themeLabel = computed(() => (settings.value.theme === 'custom'
  ? 'Custom: ' + (settings.value.prompt || '')
  : THEMES[settings.value.theme] || 'Oops / fails'))
const noteFromJob = computed(() => jobStore.job?.selectionNote || '')

const lengthOf = (c) => Math.max(0, (c.spec?.end ?? c.end ?? 0) - (c.spec?.start ?? c.start ?? 0))
const labelOf = (c) => {
  const l = settings.value.labels?.[c.id]
  return l == null ? (c.hookTitle || '') : l
}

const entries = computed(() => order.value.map((id, i) => {
  const clip = clipsById.value[id]
  return { id, clip, rank: order.value.length - i, label: labelOf(clip), length: lengthOf(clip) }
}))
const leftOut = computed(() => jobStore.clips.filter(c => !order.value.includes(c.id)))

const totalS = computed(() => rankingSeconds(entries.value.map(e => e.length), settings.value.showIntro !== false, !!settings.value.showOutro))
const tooLong = computed(() => totalS.value > maxTotalS.value)
const overShorts = computed(() => settings.value.aspect !== '16:9' && totalS.value > SHORTS_WARN_S)
const lengthChip = computed(() => (tooLong.value ? 'chip-danger' : overShorts.value ? 'chip-warning' : 'chip-success'))

const captionOptions = computed(() => [
  { value: 'own', label: "Each moment's own" },
  ...CAPTION_PRESETS.filter(p => !p.hidden).map(p => ({ value: p.id, label: p.label })),
])

// The style a moment plays in inside the video (backend _ranking_entry_style).
function entryStyle(style) {
  const out = { ...style, showHook: false, aspect: settings.value.aspect || '9:16' }
  if (out.aspect === '16:9') { out.layout = 'fit'; out.captionPosition = 'lower' }
  const preset = settings.value.captionPreset
  if (preset && preset !== 'own') out.captionPreset = preset
  return out
}

const previewProps = computed(() => ({
  title: settings.value.title || '',
  aspect: settings.value.aspect || '9:16',
  showIntro: settings.value.showIntro !== false,
  showOutro: !!settings.value.showOutro,
  outroText: settings.value.outroText || '',
  showLabels: settings.value.showLabels !== false,
  accent: ACCENT,
  entries: entries.value.filter(e => e.clip.spec).map(e => {
    const out = { rank: e.rank, label: e.label, spec: e.clip.spec, style: entryStyle(e.clip.style || {}) }
    if (e.clip.thumbUrl) out.posterUrl = e.clip.thumbUrl
    if (e.clip.shotsUrl) out.shotsUrl = e.clip.shotsUrl
    return out
  }),
}))

const render = computed(() => jobStore.rankingRender)
const rendering = computed(() => !!render.value && !['done', 'error'].includes(render.value.status))
const pct = computed(() => Math.round(Math.min(1, Math.max(0, render.value?.progress || 0)) * 100))
const canRender = computed(() => !rendering.value && !tooLong.value && entries.value.length > 0
  && !entries.value.some(e => e.clip.pendingAction))

function update(patch) { jobStore.updateRanking(patch) }

function setOrder(next) { update({ order: next }) }
function move(from, to) {
  if (to < 0 || to >= order.value.length || from === to) return
  const next = [...order.value]
  const [id] = next.splice(from, 1)
  next.splice(to, 0, id)
  setOrder(next)
}
function remove(id) {
  if (order.value.length <= 1) return
  setOrder(order.value.filter(x => x !== id))
}
// Back in as the lowest rank (the start of the countdown).
function addBack(id) {
  if (order.value.length >= maxEntries.value) return
  setOrder([id, ...order.value])
}

const dragIndex = ref(null)
const dropIndex = ref(null)
function onDragStart(i, ev) {
  dragIndex.value = i
  ev.dataTransfer.effectAllowed = 'move'
  ev.dataTransfer.setData('text/plain', String(i))
}
function onDrop(i) {
  if (dragIndex.value !== null) move(dragIndex.value, i)
  onDragEnd()
}
function onDragEnd() {
  dragIndex.value = null
  dropIndex.value = null
}

function fmtTime(s) {
  const t = Math.max(0, Math.floor(s || 0))
  const h = Math.floor(t / 3600)
  const m = Math.floor((t % 3600) / 60)
  const sec = String(t % 60).padStart(2, '0')
  return h ? h + ':' + String(m).padStart(2, '0') + ':' + sec : m + ':' + sec
}
function fmtLength(s) {
  const t = Math.round(s || 0)
  return t < 60 ? t + ' s' : Math.floor(t / 60) + ' min ' + String(t % 60).padStart(2, '0') + ' s'
}
</script>

<style scoped>
.ranking { padding: 20px; display: flex; flex-direction: column; gap: 16px; }
.rk-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.rk-sub { margin: 4px 0 0; font-size: 13px; }
.rk-body { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: 24px; align-items: start; }
@media (max-width: 900px) { .rk-body { grid-template-columns: 1fr; } }
.field { display: flex; flex-direction: column; gap: 6px; }
.rk-list-col { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.rk-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.rk-row {
  display: grid; grid-template-columns: 12px 44px 72px minmax(0, 1fr) auto; align-items: center; gap: 10px;
  padding: 8px 10px; border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface);
  cursor: grab; transition: border-color var(--ease), box-shadow var(--ease);
}
.rk-row:hover { border-color: var(--border-strong, var(--border)); }
.rk-row.dragging { opacity: 0.5; }
.rk-row.drop-before { box-shadow: 0 -2px 0 var(--accent); }
.rk-row.drop-after { box-shadow: 0 2px 0 var(--accent); }
.rk-grip { color: var(--ink-faint); display: flex; }
.rk-rank { font-weight: 700; font-size: 17px; color: var(--ink); text-align: center; }
.rk-rank.top { color: var(--accent-text); }
.rk-thumb { width: 72px; height: 44px; padding: 0; border: 0; border-radius: 6px; overflow: hidden; background: var(--bg-subtle); cursor: pointer; }
.rk-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.rk-main { min-width: 0; display: flex; flex-direction: column; gap: 4px; }
.rk-label { height: 32px; }
.rk-meta { margin: 0; font-size: 12px; display: flex; gap: 4px; min-width: 0; }
.rk-reason { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.rk-busy { color: var(--warning); }
.rk-actions { display: flex; align-items: center; gap: 2px; }
.rk-help { margin: 0; font-size: 12px; }
.rk-left-out ul { list-style: none; margin: 8px 0 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.rk-out-row { display: flex; align-items: center; gap: 10px; padding: 6px 10px; border: 1px dashed var(--border); border-radius: var(--radius); }
.rk-out-label { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13px; }
.rk-side-col { display: flex; flex-direction: column; gap: 14px; position: sticky; top: 16px; }
.rk-preview { width: 100%; max-width: 260px; margin: 0 auto; }
.rk-preview.wide { max-width: none; }
.rk-settings { display: flex; flex-direction: column; gap: 10px; }
.rk-check { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--ink); cursor: pointer; }
.rk-check input { accent-color: var(--accent); }
.rk-export { display: flex; flex-direction: column; gap: 8px; }
.rk-progress { height: 6px; border-radius: 3px; background: var(--bg-subtle); overflow: hidden; }
.rk-progress-bar { height: 100%; background: var(--accent); transition: width 300ms ease-out; }
.rk-save { margin: 0; font-size: 12px; }
</style>
