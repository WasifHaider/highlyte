<template>
  <Transition name="slide-right">
    <aside v-if="open" class="queue" aria-labelledby="queue-title" role="dialog">
      <header class="q-head">
        <h2 id="queue-title" class="q-title">Export queue</h2>
        <span class="faint q-count">{{ clips.length }} selected</span>
        <button class="q-close" aria-label="Close the export queue" @click="$emit('close')">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>
        </button>
      </header>

      <section v-if="source.platform && source.platform !== 'other'" class="q-source" aria-label="Source">
        <SourceBadge :platform="source.platform" :kind="source.kind" />
        <div class="q-source-text">
          <a v-if="source.url" :href="source.url" target="_blank" rel="noopener noreferrer" class="q-source-link">{{ source.url }}</a>
          <span v-if="source.rangeEndS" class="faint tabular">
            Clipped from {{ formatClock(source.rangeStartS || 0) }} to {{ formatClock(source.rangeEndS) }}<span v-if="source.fullDurationS"> of {{ formatClock(source.fullDurationS) }}</span>
          </span>
        </div>
        <button v-if="source.url" type="button" class="btn btn-ghost btn-sm" @click="copySource">{{ copiedSource ? 'Copied' : 'Copy link' }}</button>
      </section>

      <section class="q-campaign">
        <span class="field-label" id="q-campaign-label">Campaign</span>
        <div class="pill-group" role="group" aria-labelledby="q-campaign-label">
          <button v-for="o in CAMPAIGN_OPTIONS" :key="o.value" type="button" class="pill"
            :aria-pressed="campaign.preset === o.value" :title="o.hint" @click="jobStore.updateCampaign({ preset: o.value })">{{ o.label }}</button>
        </div>
        <template v-if="rules">
          <label class="field">
            <span class="field-label">Disclosure</span>
            <input class="input" maxlength="300" :value="campaign.disclosure" placeholder="e.g. #ad, or the program's required line"
              @input="jobStore.updateCampaign({ disclosure: $event.target.value })" />
          </label>
          <label class="field">
            <span class="field-label">Hashtags</span>
            <input class="input" maxlength="300" :value="campaign.hashtags" placeholder="#clips #podcast"
              @input="jobStore.updateCampaign({ hashtags: $event.target.value })" />
          </label>
        </template>
        <p v-if="jobStore.campaignError" class="danger-note">{{ jobStore.campaignError }}</p>
      </section>

      <p v-if="!clips.length" class="muted q-empty">Select clips on the board to queue them.</p>
      <ol v-else class="q-list">
        <li v-for="c in clips" :key="c.id" class="q-item">
          <div class="q-row">
            <img v-if="c.thumbUrl" :src="c.thumbUrl" alt="" class="q-thumb" loading="lazy" />
            <div class="q-main">
              <div class="q-name">{{ c.style?.hookTitle || c.tag || 'Clip' }}</div>
              <div class="faint q-meta tabular">{{ c.durationLabel }} · {{ c.style?.aspect || '9:16' }}<template v-if="c.vodStartLabel"> · at {{ c.vodStartLabel }} in the VOD</template></div>
              <div class="q-status" :class="statusOf(c).kind">{{ statusOf(c).text }}</div>
              <div v-if="renderOf(c)?.status === 'rendering'" class="progress-bar"><div class="progress-bar-fill" :style="{ width: `${Math.round(renderOf(c).progress || 0)}%` }"></div></div>
            </div>
            <div class="q-side">
              <span v-if="rules" class="chip" :class="checks(c).every(i => i.ok) ? 'chip-success' : 'chip-warning'">
                {{ checks(c).filter(i => i.ok).length }}/{{ checks(c).length }}
              </span>
              <a v-if="renderOf(c)?.status === 'done'" class="btn btn-secondary btn-sm" :href="clipDownloadUrl(renderOf(c).downloadUrl)">Download</a>
              <button class="btn btn-ghost btn-sm" @click="jobStore.openEditor(c.id)">Edit</button>
            </div>
          </div>
          <ul v-if="rules && checks(c).some(i => !i.ok)" class="q-missing">
            <li v-for="i in checks(c).filter(i => !i.ok)" :key="i.id">{{ i.label }}<span v-if="i.detail" class="faint"> · {{ i.detail }}</span></li>
          </ul>
          <button v-if="rules && postText(c, campaign)" type="button" class="btn btn-ghost btn-sm q-copy" @click="copy(c)">
            {{ copiedId === c.id ? 'Copied post text' : 'Copy post text' }}
          </button>
        </li>
      </ol>

      <footer class="q-foot">
        <a v-if="zipUrl" class="btn btn-secondary" :href="zipUrl">Download zip</a>
        <button class="btn btn-primary" :disabled="!jobStore.renderingEnabled || !clips.length" @click="jobStore.exportSelected()">
          {{ jobStore.renderingEnabled ? `Render ${clips.length || ''}` : 'Rendering not configured' }}
        </button>
      </footer>
    </aside>
  </Transition>
</template>

<script setup>
// The export queue: the selected clips with their render status, and the
// campaign checklist for each (utils/campaigns.js), plus the post text.
import { computed, ref } from 'vue'
import { useJobStore } from '../stores/jobStore'
import { clipDownloadUrl, rendersZipUrl } from '../services/highlyteApi'
import { CAMPAIGNS, CAMPAIGN_OPTIONS, campaignChecklist, postText } from '../utils/campaigns'
import { formatClock } from '../utils/sources'
import SourceBadge from './SourceBadge.vue'

defineProps({ open: { type: Boolean, default: false } })
defineEmits(['close'])
const jobStore = useJobStore()
const campaign = computed(() => jobStore.campaign)
// Where the video came from (platform, link, the part of a VOD that was clipped).
const source = computed(() => jobStore.job?.source || {})
const copiedSource = ref(false)
async function copySource() {
  try {
    await navigator.clipboard.writeText(source.value.url)
    copiedSource.value = true
    setTimeout(() => { copiedSource.value = false }, 1500)
  } catch { /* clipboard blocked: the link is selectable above */ }
}
const rules = computed(() => CAMPAIGNS[campaign.value.preset])
const clips = computed(() => jobStore.clips.filter(c => jobStore.selected[c.id] && c.spec))
const renderOf = (c) => jobStore.renders[c.id]
const checks = (c) => campaignChecklist(c, campaign.value, renderOf(c))

function statusOf(c) {
  if (c.pendingAction) return { kind: 'busy', text: 'Being replaced…' }
  const r = renderOf(c)
  if (!r) return { kind: 'idle', text: 'Not rendered yet' }
  if (r.status === 'done') return { kind: 'ok', text: 'Rendered' }
  if (r.status === 'error' || r.status === 'failed') return { kind: 'bad', text: r.error || 'Render failed' }
  if (r.status === 'queued') return { kind: 'busy', text: 'Queued' }
  return { kind: 'busy', text: `Rendering ${Math.round(r.progress || 0)}%` }
}

const zipUrl = computed(() => {
  const renders = jobStore.selectedRenders
  if (renders.length === 0 || renders.length !== jobStore.expectedRenderCount) return null
  if (!renders.every(r => r.status === 'done')) return null
  return rendersZipUrl(renders.map(r => r.id))
})

const copiedId = ref(null)
async function copy(c) {
  try {
    await navigator.clipboard.writeText(postText(c, campaign.value))
    copiedId.value = c.id
    setTimeout(() => { if (copiedId.value === c.id) copiedId.value = null }, 1500)
  } catch {
    copiedId.value = null
  }
}
</script>

<style scoped>
.queue {
  position: fixed; top: var(--topbar-h); right: 0; bottom: 0; z-index: 45; width: min(440px, 100vw);
  background: var(--surface); border-left: 1px solid var(--border); box-shadow: var(--shadow-pop);
  display: flex; flex-direction: column;
}
.q-head { display: flex; align-items: center; gap: 10px; padding: 16px; border-bottom: 1px solid var(--border); }
.q-title { margin: 0; font-size: 15px; font-weight: 600; }
.q-count { font-size: 12.5px; flex: 1; }
.q-close { border: none; background: none; color: var(--ink-faint); cursor: pointer; padding: 2px; }
.q-close:hover { color: var(--ink); }
.q-source { padding: 12px 16px; display: flex; align-items: center; gap: 10px; border-bottom: 1px solid var(--border); }
.q-source-text { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; font-size: 12.5px; }
.q-source-link { color: var(--accent-text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.q-campaign { padding: 16px; display: flex; flex-direction: column; gap: 12px; border-bottom: 1px solid var(--border); }
.field { display: flex; flex-direction: column; gap: 6px; }
.q-empty { padding: 16px; margin: 0; }
.q-list { list-style: none; margin: 0; padding: 8px 16px; overflow-y: auto; flex: 1; display: flex; flex-direction: column; gap: 10px; }
.q-item { border: 1px solid var(--border); border-radius: var(--radius-card); padding: 10px; display: flex; flex-direction: column; gap: 6px; }
.q-row { display: flex; gap: 10px; align-items: flex-start; }
.q-thumb { width: 40px; aspect-ratio: 9 / 16; object-fit: cover; border-radius: 6px; background: #000; flex-shrink: 0; }
.q-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.q-name { font-size: 13.5px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.q-meta { font-size: 12px; }
.q-status { font-size: 12px; color: var(--ink-soft); }
.q-status.ok { color: var(--success); }
.q-status.bad { color: var(--danger); }
.q-side { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; }
.q-missing { margin: 0; padding: 0 0 0 16px; font-size: 12px; color: var(--warning); }
.q-copy { align-self: flex-start; }
.q-foot { padding: 12px 16px; border-top: 1px solid var(--border); display: flex; justify-content: flex-end; gap: 8px; }
.progress-bar { margin-top: 4px; height: 4px; border-radius: 2px; background: var(--bg-subtle); overflow: hidden; }
.progress-bar-fill { height: 100%; background: var(--accent); transition: width .3s ease; }
</style>
