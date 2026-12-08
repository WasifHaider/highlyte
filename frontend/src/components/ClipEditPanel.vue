<template>
  <Transition :name="isMobile ? 'slide-up' : 'slide-right'">
    <aside
      v-if="clip && clip.spec"
      class="edit-panel"
      aria-labelledby="edit-panel-title"
      :role="isMobile ? 'dialog' : undefined"
      :aria-modal="isMobile ? 'true' : undefined"
    >
      <div class="panel-inner">
        <div class="panel-header">
          <div class="panel-heading">
            <h2 id="edit-panel-title" class="panel-title">Edit clip</h2>
            <div class="panel-subtitle faint tabular">{{ clip.startLabel }}–{{ clip.endLabel }}</div>
            <div class="save-status faint" :class="{ danger: showSaved && saveFailed }" role="status">
              <Transition name="fade" mode="out-in">
                <span v-if="saving" key="saving">Saving…</span>
                <span v-else-if="showSaved" key="result">{{ saveFailed ? 'Not saved' : 'Saved' }}</span>
                <span v-else key="idle"></span>
              </Transition>
            </div>
          </div>
          <button ref="closeBtn" class="close-btn" @click="jobStore.closeEditor()" aria-label="Close edit panel">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>
          </button>
        </div>

        <Transition name="fade" mode="out-in">
          <div class="panel-body" :key="clip.id">
            <div class="panel-preview">
              <RemotionPreview ref="preview" :spec="previewSpec" :clip-style="clip.style" :poster-url="clip.thumbUrl || null"
                :shots-url="clip.shotsUrl || null" auto-play
                :in-frame="loopRange ? loopRange.inFrame : null" :out-frame="loopRange ? loopRange.outFrame : null"
                @frame="f => (playFrame = f)" />
              <div v-if="clip.pendingAction" class="panel-preview-busy" aria-hidden="true"></div>
            </div>

            <label class="field">
              <span class="field-label">Hook title</span>
              <input type="text" class="input" :value="clip.style.hookTitle || ''" maxlength="80" :disabled="!!clip.pendingAction"
                @input="set({ hookTitle: $event.target.value || null })" />
            </label>
            <label class="check">
              <input type="checkbox" :checked="clip.style.showHook" :disabled="!!clip.pendingAction" @change="set({ showHook: $event.target.checked })" />
              <span class="muted">Show hook title</span>
            </label>

            <div class="field">
              <span class="field-label" id="edit-captions-label">Caption style</span>
              <CaptionPicker :model-value="clip.style.captionPreset" :accent="clip.style.accent"
                :disabled="!!clip.pendingAction" @update:model-value="v => set({ captionPreset: v })" />
            </div>

            <div class="grid-2">
              <label class="field" for="edit-layout-select">
                <span class="field-label" id="edit-layout-label">Layout</span>
                <UiSelect
                  id="edit-layout-select"
                  labelledby="edit-layout-label"
                  :model-value="clip.style.layout"
                  :options="layoutOptions"
                  :disabled="!!clip.pendingAction"
                  @update:model-value="v => set({ layout: v })"
                />
              </label>
              <label class="field" for="edit-position-select">
                <span class="field-label" id="edit-position-label">Position</span>
                <UiSelect
                  id="edit-position-select"
                  labelledby="edit-position-label"
                  :model-value="clip.style.captionPosition"
                  :options="positionOptions"
                  :disabled="clip.style.layout === 'split' || !!clip.pendingAction"
                  @update:model-value="v => set({ captionPosition: v })"
                />
              </label>
              <label class="field" for="edit-aspect-select">
                <span class="field-label" id="edit-aspect-label">Shape</span>
                <UiSelect
                  id="edit-aspect-select"
                  labelledby="edit-aspect-label"
                  :model-value="clip.style.aspect || '9:16'"
                  :options="ASPECTS"
                  :disabled="!!clip.pendingAction"
                  @update:model-value="v => set({ aspect: v })"
                />
              </label>
              <label class="field" for="edit-tighten-select">
                <span class="field-label" id="edit-tighten-label">Tighten</span>
                <UiSelect
                  id="edit-tighten-select"
                  labelledby="edit-tighten-label"
                  :model-value="clip.style.tighten || 'off'"
                  :options="TIGHTEN"
                  :disabled="!!clip.pendingAction"
                  @update:model-value="v => set({ tighten: v })"
                />
              </label>
              <label class="field" for="edit-cutaway-select">
                <span class="field-label" id="edit-cutaway-label">Cutaways</span>
                <UiSelect
                  id="edit-cutaway-select"
                  labelledby="edit-cutaway-label"
                  :model-value="clip.style.cutaway || 'fit'"
                  :options="CUTAWAYS"
                  :disabled="!!clip.pendingAction || clip.style.layout === 'fit'"
                  @update:model-value="v => set({ cutaway: v })"
                />
              </label>
              <label class="field" for="edit-zoom-select">
                <span class="field-label" id="edit-zoom-label">Zoom</span>
                <UiSelect
                  id="edit-zoom-select"
                  labelledby="edit-zoom-label"
                  :model-value="clip.style.zoom || 'off'"
                  :options="ZOOMS"
                  :disabled="clip.style.layout === 'fit' || !!clip.pendingAction"
                  @update:model-value="v => set({ zoom: v })"
                />
              </label>
              <label class="field" for="edit-font-select">
                <span class="field-label" id="edit-font-label">Hook font</span>
                <UiSelect
                  id="edit-font-select"
                  labelledby="edit-font-label"
                  :model-value="clip.style.font || 'montserrat'"
                  :options="FONTS"
                  :disabled="!!clip.pendingAction"
                  @update:model-value="v => set({ font: v })"
                />
              </label>
              <label class="field" for="edit-caption-font-select">
                <span class="field-label" id="edit-caption-font-label">Caption font</span>
                <UiSelect
                  id="edit-caption-font-select"
                  labelledby="edit-caption-font-label"
                  :model-value="clip.style.captionFont || 'preset'"
                  :options="CAPTION_FONTS"
                  :disabled="!!clip.pendingAction"
                  @update:model-value="v => set({ captionFont: v })"
                />
              </label>
              <label class="field" for="edit-progress-select">
                <span class="field-label" id="edit-progress-label">Progress bar</span>
                <UiSelect
                  id="edit-progress-select"
                  labelledby="edit-progress-label"
                  :model-value="clip.style.progressBar || 'off'"
                  :options="PROGRESS_BARS"
                  :disabled="!!clip.pendingAction"
                  @update:model-value="v => set({ progressBar: v })"
                />
              </label>
              <div class="field">
                <span class="field-label" id="edit-accent-label">Accent colour</span>
                <UiColorField
                  labelledby="edit-accent-label"
                  :model-value="clip.style.accent"
                  :disabled="!!clip.pendingAction"
                  @update:model-value="v => set({ accent: v })"
                />
              </div>
            </div>

            <div v-if="clip.spec.wordsApprox" class="approx-note faint">Approximate caption sync</div>

            <hr class="divider" />

            <TrimEditor :key="clip.id" :clip="clip" :limits="jobStore.job?.lengthLimits || null" :frame="playFrame"
              @draft="b => (trimDraft = b)" @seek="f => preview?.seekTo(f)" @loop="r => onLoop(r)" />

            <hr class="divider" />

            <div :class="{ 'controls-disabled': clip.pendingAction }">
              <CaptionEditor :key="clip.id" :clip-id="clip.id" :words="clip.spec.words" :edited="!!clip.captionsEdited"
                :start="clip.spec.version === 2 ? clip.spec.start : null" :end="clip.spec.version === 2 ? clip.spec.end : null"
                :revision="clip.revision || 0" :pending="!!clip.pendingAction"
                @draft="w => jobStore.setCaptionDraft(clip.id, w)" />
            </div>
          </div>
        </Transition>
      </div>
    </aside>
  </Transition>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useJobStore } from '../stores/jobStore'
import CaptionEditor from './CaptionEditor.vue'
import TrimEditor from './TrimEditor.vue'
import RemotionPreview from './RemotionPreview.vue'
import UiSelect from './ui/UiSelect.vue'
import UiColorField from './ui/UiColorField.vue'
import { ASPECTS, CAPTION_FONTS, CUTAWAYS, FONTS, LAYOUTS, PROGRESS_BARS, TIGHTEN, ZOOMS, layoutAllowed } from '../utils/clipStyle'
import CaptionPicker from './CaptionPicker.vue'
import { toClipTime } from '@renderer/lib/timeline'

const SAVED_MESSAGE_MS = 1500

const jobStore = useJobStore()
const clip = computed(() => jobStore.clips.find(c => c.id === jobStore.editingClipId))
const clipTime = computed(() => toClipTime(clip.value.spec))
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
watch(() => clip.value?.id, () => { trimDraft.value = null; loopRange.value = null; playFrame.value = null })
const closeBtn = ref(null)

// Quiet "Saving…"/"Saved" feedback for style and trim changes, derived from
// the store's existing (debounced) save-tracking maps; purely additive, it
// doesn't touch save behaviour.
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
// A different clip's save state must not leak "Saved" onto the newly opened one.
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
  if (e.key === 'Escape' && jobStore.editingClipId) jobStore.closeEditor()
}

// Below 1024px the panel is a full-screen sheet over the page, not a side
// column, so the page behind it must not scroll while it's open. Driven off
// a media query listener (not just a clip watcher) so resizing the viewport
// across the breakpoint while the sheet is open updates the lock too.
const mobileSheetQuery = window.matchMedia('(max-width: 1023px)')
const isMobile = ref(mobileSheetQuery.matches)
function updateScrollLock() {
  document.body.style.overflow = clip.value && mobileSheetQuery.matches ? 'hidden' : ''
}
function updateIsMobile() {
  isMobile.value = mobileSheetQuery.matches
}

// The triggering Edit button (ClipCard) is whatever had focus right before
// the panel opened; storing it here lets close() hand focus back to it.
let previouslyFocused = null

onMounted(() => {
  window.addEventListener('keydown', onKeydown)
  mobileSheetQuery.addEventListener('change', updateScrollLock)
  mobileSheetQuery.addEventListener('change', updateIsMobile)
})
onUnmounted(() => {
  window.removeEventListener('keydown', onKeydown)
  mobileSheetQuery.removeEventListener('change', updateScrollLock)
  mobileSheetQuery.removeEventListener('change', updateIsMobile)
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
</script>

<style scoped>
.edit-panel {
  /* Wide enough that two-column selects and caption lines aren't truncated. */
  width: clamp(380px, 34vw, 460px); flex-shrink: 0; margin-left: auto; border-left: 1px solid var(--border); background: #fff;
  position: sticky; top: 56px; height: calc(100vh - 56px); overflow-y: auto;
}
.panel-inner { padding: 24px; }
.panel-header { display: flex; align-items: flex-start; justify-content: space-between; margin-bottom: 24px; }
.panel-title { font-size: 15px; font-weight: 600; margin: 0; }
.panel-subtitle { font-size: 12.5px; margin-top: 4px; }
.save-status { font-size: 12px; margin-top: 4px; min-height: 15px; }
.save-status.danger { color: var(--danger); }
.close-btn {
  border: none; background: transparent; color: var(--ink-faint); cursor: pointer; padding: 2px;
  display: inline-flex; align-items: center; justify-content: center;
}
.close-btn:hover { color: var(--ink); }
.panel-body { display: flex; flex-direction: column; gap: 20px; min-width: 0; }
/* The outgoing clip's fields fade out under the incoming ones during the
   cross-fade; block clicks on them so a stray click can't land on a field
   that belongs to the clip already being replaced. */
.panel-body.fade-leave-active { pointer-events: none; }
.panel-preview { position: relative; width: min(100%, 240px); margin: 0 auto; }
.panel-preview-busy { position: absolute; inset: 0; border-radius: 10px; background: rgba(255,255,255,0.5); }
.field { display: flex; flex-direction: column; gap: 6px; min-width: 0; width: 100%; }
.field-label { font-size: 12.5px; font-weight: 500; }
.check { display: flex; align-items: center; gap: 8px; font-size: 12.5px; margin-top: -12px; }
.grid-2 { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px; }
.approx-note { font-size: 12px; }
.divider { border: none; border-top: 1px solid var(--border); margin: 0; }
/* CSS-only disable: a pending swap/regenerate is blocked here by dimming and
   swallowing clicks. CaptionEditor also closes itself when the action starts
   (its `pending` prop), so it is never left open and unreachable. */
.controls-disabled { opacity: .6; pointer-events: none; }

@media (max-width: 1023px) {
  .edit-panel {
    position: fixed; inset: 0; top: 0; width: 100%;
    height: 100vh; height: 100dvh;
    z-index: 60; border-left: none;
  }
}
</style>
