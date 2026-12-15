<template>
  <Transition name="fade">
    <div v-if="clip && clip.spec" class="editor" role="dialog" aria-modal="true" aria-labelledby="editor-title">
      <header class="ed-head">
        <button ref="closeBtn" class="btn btn-ghost btn-sm back-btn" @click="jobStore.closeEditor()" aria-label="Back to the clips">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m15 18-6-6 6-6"/></svg>
          <span class="back-label">Clips</span>
        </button>
        <div class="ed-heading">
          <h2 id="editor-title" class="ed-title">{{ title }}</h2>
          <div class="ed-sub faint tabular">
            {{ clip.startLabel }}–{{ clip.endLabel }}<template v-if="clip.score != null"> · score {{ clip.score }}</template>
          </div>
        </div>
        <div class="save-status faint" :class="{ danger: showSaved && saveFailed }" role="status">
          <Transition name="fade" mode="out-in">
            <span v-if="saving" key="saving">Saving…</span>
            <span v-else-if="showSaved" key="result">{{ saveFailed ? 'Not saved' : 'Saved' }}</span>
            <span v-else key="idle"></span>
          </Transition>
        </div>
        <div class="ed-actions">
          <div class="ed-nav" role="group" aria-label="Other clips">
            <button class="btn btn-ghost btn-sm" :disabled="index <= 0" aria-label="Previous clip" @click="go(-1)">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m15 18-6-6 6-6"/></svg>
            </button>
            <span class="tabular faint">{{ index + 1 }} / {{ jobStore.clips.length }}</span>
            <button class="btn btn-ghost btn-sm" :disabled="index >= jobStore.clips.length - 1" aria-label="Next clip" @click="go(1)">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>
            </button>
          </div>
          <button class="btn btn-secondary btn-sm" :disabled="!!clip.pendingAction || anyPending" @click="replaceOpen = true">Replace moment</button>
          <button v-if="clip.undoCount" class="btn btn-ghost btn-sm" :disabled="!!clip.pendingAction" @click="jobStore.undoClip(clip.id)">Undo replace</button>
        </div>
      </header>

      <div class="ed-body" :key="clip.id">
        <section class="ed-left" aria-label="Transcript">
          <h3 class="col-title">Transcript</h3>
          <TranscriptPane :clip="clip" :frame="playFrame" @seek="f => preview?.seekTo(f)" />
          <div :class="{ 'controls-disabled': clip.pendingAction }" class="ed-captions">
            <CaptionEditor :key="clip.id" :clip-id="clip.id" :words="clip.spec.words" :edited="!!clip.captionsEdited"
              :start="clip.spec.version === 2 ? clip.spec.start : null" :end="clip.spec.version === 2 ? clip.spec.end : null"
              :revision="clip.revision || 0" :pending="!!clip.pendingAction"
              @draft="w => jobStore.setCaptionDraft(clip.id, w)" />
          </div>
        </section>

        <section class="ed-centre" aria-label="Preview and timeline">
          <div class="ed-preview" :style="{ '--ratio': ratio }">
            <RemotionPreview ref="preview" :spec="previewSpec" :clip-style="clip.style" :poster-url="clip.thumbUrl || null"
              :shots-url="clip.shotsUrl || null" auto-play
              :in-frame="loopRange ? loopRange.inFrame : null" :out-frame="loopRange ? loopRange.outFrame : null"
              @frame="f => (playFrame = f)" />
            <div v-if="clip.pendingAction" class="ed-preview-busy" aria-hidden="true"></div>
          </div>
          <div v-if="clip.actionError" class="danger-note">{{ clip.actionError }}</div>
          <div v-if="clip.spec.wordsApprox" class="approx-note faint">Approximate caption sync</div>
          <div class="ed-timeline">
            <TrimEditor :key="clip.id" :clip="clip" :limits="jobStore.job?.lengthLimits || null" :frame="playFrame"
              @draft="b => (trimDraft = b)" @seek="f => preview?.seekTo(f)" @loop="r => onLoop(r)" />
          </div>
        </section>

        <section class="ed-right" aria-label="Clip settings">
          <div class="tabs" role="tablist" aria-label="Clip settings">
            <button v-for="t in TABS" :key="t.id" type="button" role="tab" class="tab" :aria-selected="tab === t.id"
              :id="`ed-tab-${t.id}`" :aria-controls="`ed-panel-${t.id}`" @click="tab = t.id">{{ t.label }}</button>
          </div>

          <div v-show="tab === 'captions'" :id="'ed-panel-captions'" role="tabpanel" aria-labelledby="ed-tab-captions" class="tab-panel">
            <div class="field">
              <span class="field-label">Caption style</span>
              <CaptionPicker :model-value="clip.style.captionPreset" :accent="clip.style.accent"
                :disabled="!!clip.pendingAction" @update:model-value="v => set({ captionPreset: v })" />
            </div>
            <div class="grid-2">
              <label class="field">
                <span class="field-label" id="edit-caption-font-label">Caption font</span>
                <UiSelect labelledby="edit-caption-font-label" :model-value="clip.style.captionFont || 'preset'" :options="CAPTION_FONTS"
                  :disabled="!!clip.pendingAction" @update:model-value="v => set({ captionFont: v })" />
              </label>
              <label class="field">
                <span class="field-label" id="edit-position-label">Position</span>
                <UiSelect labelledby="edit-position-label" :model-value="clip.style.captionPosition" :options="positionOptions"
                  :disabled="clip.style.layout === 'split' || !!clip.pendingAction" @update:model-value="v => set({ captionPosition: v })" />
              </label>
            </div>
            <div class="field">
              <span class="field-label" id="edit-accent-label">Accent colour</span>
              <UiColorField labelledby="edit-accent-label" :model-value="clip.style.accent" :disabled="!!clip.pendingAction"
                @update:model-value="v => set({ accent: v })" />
            </div>
          </div>

          <div v-show="tab === 'layout'" :id="'ed-panel-layout'" role="tabpanel" aria-labelledby="ed-tab-layout" class="tab-panel">
            <div class="field">
              <span class="field-label" id="edit-layout-label">Layout</span>
              <div class="pill-group" role="group" aria-labelledby="edit-layout-label">
                <button v-for="l in layoutOptions" :key="l.value" type="button" class="pill" :aria-pressed="clip.style.layout === l.value"
                  :disabled="l.disabled || !!clip.pendingAction" @click="set({ layout: l.value })">{{ l.label }}</button>
              </div>
            </div>
            <div class="grid-2">
              <label class="field">
                <span class="field-label" id="edit-aspect-label">Shape</span>
                <UiSelect labelledby="edit-aspect-label" :model-value="clip.style.aspect || '9:16'" :options="ASPECTS"
                  :disabled="!!clip.pendingAction" @update:model-value="v => set({ aspect: v })" />
              </label>
              <label class="field">
                <span class="field-label" id="edit-tighten-label">Tighten</span>
                <UiSelect labelledby="edit-tighten-label" :model-value="clip.style.tighten || 'off'" :options="TIGHTEN"
                  :disabled="!!clip.pendingAction" @update:model-value="v => set({ tighten: v })" />
              </label>
              <label class="field">
                <span class="field-label" id="edit-cutaway-label">Cutaways</span>
                <UiSelect labelledby="edit-cutaway-label" :model-value="clip.style.cutaway || 'fit'" :options="CUTAWAYS"
                  :disabled="!!clip.pendingAction || clip.style.layout === 'fit' || clip.style.layout === 'gameplay'"
                  @update:model-value="v => set({ cutaway: v })" />
              </label>
              <label class="field">
                <span class="field-label" id="edit-zoom-label">Zoom</span>
                <UiSelect labelledby="edit-zoom-label" :model-value="clip.style.zoom || 'off'" :options="ZOOMS"
                  :disabled="clip.style.layout === 'fit' || clip.style.layout === 'gameplay' || !!clip.pendingAction"
                  @update:model-value="v => set({ zoom: v })" />
              </label>
              <label class="field">
                <span class="field-label" id="edit-progress-label">Progress bar</span>
                <UiSelect labelledby="edit-progress-label" :model-value="clip.style.progressBar || 'off'" :options="PROGRESS_BARS"
                  :disabled="!!clip.pendingAction" @update:model-value="v => set({ progressBar: v })" />
              </label>
            </div>
          </div>

          <div v-show="tab === 'hook'" :id="'ed-panel-hook'" role="tabpanel" aria-labelledby="ed-tab-hook" class="tab-panel">
            <label class="field">
              <span class="field-label">Hook title</span>
              <input type="text" class="input" :value="clip.style.hookTitle || ''" maxlength="80" :disabled="!!clip.pendingAction"
                @input="set({ hookTitle: $event.target.value || null })" />
            </label>
            <label class="check">
              <input type="checkbox" :checked="clip.style.showHook" :disabled="!!clip.pendingAction" @change="set({ showHook: $event.target.checked })" />
              <span class="muted">Show the hook title for the first 2.5 s</span>
            </label>
            <label class="field">
              <span class="field-label" id="edit-font-label">Hook font</span>
              <UiSelect labelledby="edit-font-label" :model-value="clip.style.font || 'montserrat'" :options="FONTS"
                :disabled="!!clip.pendingAction" @update:model-value="v => set({ font: v })" />
            </label>
            <p v-if="clip.reason" class="reason faint">Why this moment: {{ clip.reason }}</p>
          </div>

          <div v-show="tab === 'post'" :id="'ed-panel-post'" role="tabpanel" aria-labelledby="ed-tab-post" class="tab-panel">
            <PostPanel :clip="clip" />
          </div>
        </section>
      </div>

      <ReplacePanel v-if="replaceOpen" :clip="clip" @close="replaceOpen = false" />
    </div>
  </Transition>
</template>

<script setup>
// The full-screen clip editor: transcript on the left, the 9:16 preview and
// its timeline in the middle, settings in tabs on the right. Everything
// saves as it changes (jobStore's debounced saves).
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useJobStore } from '../stores/jobStore'
import CaptionEditor from './CaptionEditor.vue'
import TrimEditor from './TrimEditor.vue'
import TranscriptPane from './TranscriptPane.vue'
import RemotionPreview from './RemotionPreview.vue'
import ReplacePanel from './ReplacePanel.vue'
import PostPanel from './PostPanel.vue'
import UiSelect from './ui/UiSelect.vue'
import UiColorField from './ui/UiColorField.vue'
import { ASPECTS, CAPTION_FONTS, CUTAWAYS, FONTS, LAYOUTS, PROGRESS_BARS, TIGHTEN, ZOOMS, layoutAllowed } from '../utils/clipStyle'
import CaptionPicker from './CaptionPicker.vue'
import { toClipTime } from '@renderer/lib/timeline'
import { sizeFor } from '@renderer/constants'

const SAVED_MESSAGE_MS = 1500
const TABS = [
  { id: 'captions', label: 'Captions' },
  { id: 'layout', label: 'Layout' },
  { id: 'hook', label: 'Hook' },
  { id: 'post', label: 'Post' },
]

const jobStore = useJobStore()
const clip = computed(() => jobStore.clips.find(c => c.id === jobStore.editingClipId))
const index = computed(() => jobStore.clips.findIndex(c => c.id === jobStore.editingClipId))
const anyPending = computed(() => jobStore.clips.some(c => c.pendingAction))
const clipTime = computed(() => toClipTime(clip.value.spec))
const title = computed(() => clip.value?.style?.hookTitle || clip.value?.tag || 'Edit clip')
const ratio = computed(() => {
  const s = sizeFor(clip.value?.style?.aspect)
  return s.width / s.height
})
const tab = ref('captions')
const replaceOpen = ref(false)

// Live caption edits and a trim being dragged preview before they're saved.
const trimDraft = ref(null)
const playFrame = ref(null)
const loopRange = ref(null)
const preview = ref(null)
const previewSpec = computed(() => {
  const draft = jobStore.captionDrafts[clip.value.id]
  let spec = draft ? { ...clip.value.spec, words: draft } : clip.value.spec
  if (trimDraft.value) spec = { ...spec, ...trimDraft.value }
  return spec
})
function onLoop(range) {
  loopRange.value = range
  if (range) {
    preview.value?.seekTo(range.inFrame)
    preview.value?.play()
  }
}
watch(() => clip.value?.id, () => { trimDraft.value = null; loopRange.value = null; playFrame.value = null; replaceOpen.value = false })

function go(step) {
  const next = jobStore.clips[index.value + step]
  if (next?.spec) jobStore.openEditor(next.id)
}

// Quiet "Saving…"/"Saved" feedback, derived from the store's save tracking.
const saving = computed(() => !!clip.value && jobStore.savingClip(clip.value.id))
const saveFailed = computed(() => !!clip.value && jobStore.clipSaveFailed(clip.value.id))
const showSaved = ref(false)
let savedTimer = null
watch(saving, (isSaving, wasSaving) => {
  clearTimeout(savedTimer)
  if (!isSaving && wasSaving) {
    showSaved.value = true
    savedTimer = setTimeout(() => { showSaved.value = false }, SAVED_MESSAGE_MS)
  } else {
    showSaved.value = false
  }
})
watch(clip, () => {
  clearTimeout(savedTimer)
  showSaved.value = false
})

const layoutOptions = computed(() => LAYOUTS.map(l => ({
  value: l.value,
  label: l.label + (l.value === clipTime.value.reframe.auto ? ' (auto)' : ''),
  disabled: !layoutAllowed(l.value, clipTime.value.reframe),
})))
const positionOptions = [
  { value: 'lower', label: 'Lower third' },
  { value: 'middle', label: 'Middle' },
]

function set(patch) {
  jobStore.updateStyle(clip.value.id, patch)
}

function onKeydown(e) {
  if (e.key !== 'Escape' || !jobStore.editingClipId || replaceOpen.value) return
  // Escape inside a field leaves the field first.
  if (['INPUT', 'TEXTAREA'].includes(document.activeElement?.tagName)) { document.activeElement.blur(); return }
  jobStore.closeEditor()
}

// The page behind the full-screen editor must not scroll while it's open.
function updateScrollLock() {
  document.body.style.overflow = clip.value ? 'hidden' : ''
}

// The triggering Edit button is whatever had focus right before the editor
// opened; closing hands focus back to it.
let previouslyFocused = null

onMounted(() => window.addEventListener('keydown', onKeydown))
onUnmounted(() => {
  window.removeEventListener('keydown', onKeydown)
  document.body.style.overflow = ''
  clearTimeout(savedTimer)
})

watch(clip, (newClip, oldClip) => {
  updateScrollLock()
  if (newClip && !oldClip) {
    previouslyFocused = document.activeElement
    nextTick(() => closeBtn.value?.focus())
  } else if (!newClip && oldClip) {
    previouslyFocused?.focus?.()
    previouslyFocused = null
  }
}, { immediate: true })
const closeBtn = ref(null)
</script>

<style scoped>
.editor {
  position: fixed; inset: 0; z-index: 60; background: var(--bg); color: var(--ink);
  display: flex; flex-direction: column;
}
.ed-head {
  height: var(--topbar-h); flex-shrink: 0; display: flex; align-items: center; gap: 16px;
  padding: 0 16px; border-bottom: 1px solid var(--border); background: var(--surface);
}
.back-btn { gap: 4px; }
.ed-heading { min-width: 0; flex: 1; }
.ed-title { margin: 0; font-size: 14.5px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ed-sub { font-size: 12px; }
.save-status { font-size: 12px; min-width: 64px; text-align: right; }
.save-status.danger { color: var(--danger); }
.ed-actions { display: flex; align-items: center; gap: 8px; }
.ed-nav { display: flex; align-items: center; gap: 2px; font-size: 12px; margin-right: 4px; }

.ed-body {
  flex: 1; min-height: 0; display: grid;
  grid-template-columns: minmax(260px, 340px) minmax(0, 1fr) minmax(300px, 380px);
}
.ed-left, .ed-right { min-height: 0; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 14px; }
.ed-left { border-right: 1px solid var(--border); background: var(--surface); }
.ed-right { border-left: 1px solid var(--border); background: var(--surface); }
.col-title { margin: 0; font-size: 11px; font-weight: 600; letter-spacing: .06em; text-transform: uppercase; color: var(--ink-soft); }
.ed-captions { border-top: 1px solid var(--border); padding-top: 12px; }
.ed-centre { min-height: 0; overflow-y: auto; padding: 16px 24px; display: flex; flex-direction: column; align-items: center; gap: 12px; }
.ed-preview {
  position: relative; flex-shrink: 0;
  height: calc(100vh - var(--topbar-h) - 250px); min-height: 320px;
  aspect-ratio: var(--ratio); max-width: 100%;
}
.ed-preview :deep(.remotion-preview-wrap) { height: 100%; width: auto; max-width: 100%; }
.ed-preview-busy { position: absolute; inset: 0; border-radius: 10px; background: var(--veil); }
.ed-timeline { width: 100%; max-width: 760px; }
.approx-note { font-size: 12px; }

.tabs { display: flex; gap: 2px; background: var(--bg-subtle); border: 1px solid var(--border); border-radius: var(--radius-pill); padding: 3px; }
.tab {
  flex: 1; border: none; background: transparent; color: var(--ink-soft); cursor: pointer;
  font: 600 12.5px var(--font-sans); height: 30px; border-radius: var(--radius-pill);
}
.tab[aria-selected="true"] { background: var(--accent); color: var(--on-accent); }
.tab-panel { display: flex; flex-direction: column; gap: 16px; }
.field { display: flex; flex-direction: column; gap: 6px; min-width: 0; width: 100%; }
.check { display: flex; align-items: center; gap: 8px; font-size: 12.5px; }
.grid-2 { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px; }
.reason { font-size: 12.5px; margin: 0; }
.controls-disabled { opacity: .6; pointer-events: none; }

@media (max-width: 1279px) {
  .ed-body { grid-template-columns: minmax(240px, 300px) minmax(0, 1fr) minmax(280px, 340px); }
}
@media (max-width: 1023px) {
  .ed-body { display: flex; flex-direction: column; overflow-y: auto; }
  .ed-body > section { flex-shrink: 0; }
  .ed-left :deep(.tp-lines) { max-height: 50vh; }
  .ed-centre { order: 1; overflow: visible; padding: 16px; }
  .ed-right { order: 2; overflow: visible; border-left: none; border-top: 1px solid var(--border); }
  .ed-left { order: 3; overflow: visible; border-right: none; border-top: 1px solid var(--border); }
  .ed-preview { height: auto; width: min(100%, 300px); }
  .ed-preview :deep(.remotion-preview-wrap) { width: 100%; height: auto; }
  .back-label, .ed-nav span, .save-status { display: none; }
  .ed-head { gap: 8px; padding: 0 8px; }
}
@media (max-width: 640px) {
  .ed-heading { display: none; }
  .ed-actions { margin-left: auto; }
}
</style>
