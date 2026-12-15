<template>
  <div class="page">
    <section class="hero">
      <p class="eyebrow">New project</p>
      <h1 class="hero-title">{{ mode === 'ranking' ? 'Turn a video into a Top N countdown' : 'Turn a long video into vertical clips' }}</h1>
      <p class="hero-sub" v-if="mode === 'ranking'">
        Paste a YouTube, Twitch or Kick link, or upload a video. Highlyte finds the best moments for a theme, like the oops moments in a MrBeast video, and ranks them into one countdown video.
      </p>
      <p class="hero-sub" v-else>
        Paste a YouTube, Twitch or Kick link, or upload a video. Highlyte finds the best moments and cuts them into captioned 9:16 clips.
      </p>

      <div
        class="hero-form"
        :class="{ 'drop-target': dragging }"
        @dragover.prevent="onDragOver"
        @dragleave="dragging = false"
        @drop.prevent="onDrop"
      >
        <div class="mode-row">
          <div class="segmented mode-switch" role="group" aria-label="What to make">
            <button v-for="opt in MODES" :key="opt.value" type="button" :aria-pressed="mode === opt.value"
              :title="opt.hint" @click="mode = opt.value">{{ opt.label }}</button>
          </div>
          <span class="faint mode-hint">{{ MODES.find(o => o.value === mode).hint }}</span>
        </div>
        <div class="link-field">
          <input
            v-model="url"
            type="text"
            placeholder="Paste a YouTube, Twitch or Kick link"
            class="input hero-input"
            :aria-invalid="!!sourceProblem && !!source?.error"
            aria-describedby="source-note"
            @keyup.enter="onGenerate"
          />
          <SourceBadge v-if="source && source.platform !== 'other'" class="link-badge" :platform="source.platform" :kind="source.kind" />
        </div>
        <div v-if="source?.error || probe.error || probe.loading || probe.info" id="source-note" class="source-note" aria-live="polite">
          <p v-if="source?.error" class="danger-note">{{ source.error }}</p>
          <p v-else-if="probe.error" class="danger-note">{{ probe.error }}</p>
          <p v-else-if="probe.loading" class="muted">Reading the link…</p>
          <p v-else-if="probe.info" class="muted">
            <strong class="source-title">{{ probe.info.title }}</strong>
            <span v-if="probe.info.channel"> · {{ probe.info.channel }}</span>
            <span v-if="probe.info.duration" class="tabular"> · {{ formatClock(probe.info.duration) }}</span>
          </p>
        </div>
        <div v-if="isVod" class="range-row">
          <span class="option-label" id="opt-range">Part to clip</span>
          <div class="range-fields" role="group" aria-labelledby="opt-range">
            <label class="range-field"><span class="faint">From</span>
              <input v-model="rangeStart" class="input range-input tabular" inputmode="numeric" placeholder="0:00:00" autocomplete="off" />
            </label>
            <label class="range-field"><span class="faint">To</span>
              <input v-model="rangeEnd" class="input range-input tabular" inputmode="numeric" placeholder="end" autocomplete="off" />
            </label>
          </div>
          <span class="option-hint" :class="needsRange || sourceProblem ? '' : 'faint'">
            <template v-if="sourceProblem && !source?.error && !probe.error">{{ sourceProblem }}</template>
            <template v-else-if="rangePicked">Clipping {{ formatClock(rangeFrom) }} to {{ formatClock(rangeTo) }} ({{ formatClock(rangeTo - rangeFrom) }}).</template>
            <template v-else-if="needsRange">This stream is longer than {{ formatClock(maxS) }}: pick the part to clip.</template>
            <template v-else>Optional. Leave empty to use the whole VOD (up to {{ formatClock(maxS) }} at a time).</template>
          </span>
        </div>
        <div class="hero-controls">
          <div class="segmented" role="group" aria-label="Spoken language">
            <button
              v-for="opt in LANGUAGES"
              :key="opt.value"
              type="button"
              :aria-pressed="language === opt.value"
              @click="language = opt.value"
            >{{ opt.label }}</button>
          </div>
          <button class="btn btn-primary" :disabled="submitting || !canGenerate" @click="onGenerate">
            <BusyLabel :busy="submitting" idle="Generate" busy-text="Starting…" />
          </button>
        </div>
        <div v-if="mode === 'ranking'" class="hero-options">
          <div class="option-group">
            <span class="option-label" id="opt-theme">Rank the</span>
            <div class="pill-group" role="group" aria-labelledby="opt-theme">
              <button v-for="opt in RANKING_THEMES" :key="opt.value" type="button" class="pill"
                :aria-pressed="rankingTheme === opt.value" :title="opt.hint" @click="rankingTheme = opt.value">{{ opt.label }}</button>
            </div>
            <input v-if="rankingTheme === 'custom'" v-model="rankingPrompt" class="input" maxlength="200"
              placeholder="Describe the moments, e.g. times someone gets soaked" aria-label="Moments to rank" />
            <span class="option-hint faint">{{ RANKING_THEMES.find(o => o.value === rankingTheme).hint }}. Found from screams, laughter, reactions and what is said.</span>
          </div>
          <div class="option-group">
            <span class="option-label" id="opt-count">How many</span>
            <div class="pill-group" role="group" aria-labelledby="opt-count">
              <button v-for="n in RANKING_COUNTS" :key="n" type="button" class="pill tabular"
                :aria-pressed="rankingCount === n" @click="rankingCount = n">Top {{ n }}</button>
            </div>
          </div>
          <div class="option-group">
            <span class="option-label" id="opt-shape">Shape</span>
            <div class="pill-group" role="group" aria-labelledby="opt-shape">
              <button v-for="opt in RANKING_SHAPES" :key="opt.value" type="button" class="pill"
                :aria-pressed="rankingAspect === opt.value" :title="opt.hint" @click="rankingAspect = opt.value">{{ opt.label }}</button>
            </div>
            <span class="option-hint faint">{{ RANKING_SHAPES.find(o => o.value === rankingAspect).hint }}. You can change it before exporting.</span>
          </div>
        </div>
        <div v-else class="hero-options">
          <div class="option-group">
            <span class="option-label" id="opt-type">What is it?</span>
            <div class="pill-group" role="group" aria-labelledby="opt-type">
              <button v-for="opt in CONTENT_TYPES" :key="opt.value" type="button" class="pill"
                :aria-pressed="contentType === opt.value" :title="opt.hint" @click="contentType = opt.value">{{ opt.label }}</button>
            </div>
          </div>
          <div class="option-group">
            <span class="option-label" id="opt-campaign">Campaign</span>
            <div class="pill-group" role="group" aria-labelledby="opt-campaign">
              <button v-for="opt in CAMPAIGN_OPTIONS" :key="opt.value" type="button" class="pill"
                :aria-pressed="campaign === opt.value" :title="opt.hint" @click="campaign = opt.value">{{ opt.label }}</button>
            </div>
            <span v-if="campaign !== 'none'" class="option-hint faint">
              {{ CAMPAIGN_OPTIONS.find(o => o.value === campaign).hint }} · captions on · 1080p. The export queue checks each clip.
            </span>
          </div>
          <div class="option-group">
            <span class="option-label" id="opt-length">Clip length</span>
            <div class="pill-group" role="group" aria-labelledby="opt-length">
              <button v-for="opt in CLIP_LENGTHS" :key="opt.value" type="button" class="pill"
                :aria-pressed="clipLength === opt.value" @click="clipLength = opt.value">{{ opt.label }}</button>
            </div>
          </div>
        </div>
        <template v-if="upload.enabled">
          <div v-if="upload.active" class="upload-row" aria-live="polite">
            <div class="upload-head">
              <span class="upload-name">{{ upload.name }}</span>
              <span class="upload-stats tabular">{{ uploadStats }}</span>
              <button class="btn btn-ghost btn-sm" @click="upload.cancel()">Cancel</button>
            </div>
            <div class="progress-bar" role="progressbar" :aria-valuenow="Math.round(upload.percent)" aria-valuemin="0" aria-valuemax="100">
              <div class="progress-bar-fill" :style="{ width: upload.percent + '%' }"></div>
            </div>
          </div>
          <div v-else class="upload-cta">
            <span class="faint">or</span>
            <button class="btn btn-secondary btn-sm" :disabled="submitting" @click="fileInput.click()">Upload a video</button>
            <span class="faint upload-hint">MP4, MOV, MKV, WebM, up to 5 GB. You can drop it here too.</span>
          </div>
          <input ref="fileInput" type="file" :accept="UPLOAD_ACCEPT" class="visually-hidden" tabindex="-1" @change="onPick" />
        </template>
      </div>
      <Transition name="fade">
        <p v-if="generateError || upload.error" class="danger-note hero-error">{{ generateError || upload.error }}</p>
      </Transition>
    </section>

    <section v-if="loading || error || projects.length" class="recent">
      <div class="section-head">
        <h2 class="section-title">Recent projects</h2>
        <router-link to="/projects" class="btn btn-ghost btn-sm">View all</router-link>
      </div>
      <p v-if="error" class="muted state-msg">
        {{ error }} <button class="btn btn-ghost btn-sm" @click="reload">Retry</button>
      </p>
      <div v-else-if="loading" class="grid" aria-busy="true">
        <SkeletonCard v-for="i in HOME_SKELETON_COUNT" :key="i" variant="project" />
      </div>
      <TransitionGroup v-else name="rise" tag="div" class="grid" appear>
        <ProjectCard v-for="p in projects" :key="p.id" :project="p" @deleted="reload" @retried="reload" />
      </TransitionGroup>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import ProjectCard from '../components/ProjectCard.vue'
import SkeletonCard from '../components/ui/SkeletonCard.vue'
import BusyLabel from '../components/ui/BusyLabel.vue'
import SourceBadge from '../components/SourceBadge.vue'
import { formatClock, parseClock } from '../utils/sources'
import { useProjects } from '../composables/useProjects'
import { useGenerate } from '../composables/useGenerate'
import { useUploadStore } from '../stores/uploadStore'
import { UPLOAD_ACCEPT } from '../services/uploader'

const RECENT_LIMIT = 6
const HOME_SKELETON_COUNT = 4
const { projects, loading, error, reload } = useProjects(() => ({ limit: RECENT_LIMIT }))
const {
  url, language, contentType, clipLength, campaign, options, submitting, error: generateError,
  LANGUAGES, CONTENT_TYPES, CLIP_LENGTHS, CAMPAIGN_OPTIONS, onGenerate,
  rangeStart, rangeEnd, source, isVod, probe, maxS, needsRange, sourceProblem, canGenerate,
  mode, rankingCount, rankingTheme, rankingPrompt, rankingAspect, rankingProblem,
  MODES, RANKING_THEMES, RANKING_COUNTS, RANKING_SHAPES,
} = useGenerate()


// The typed range as seconds, for the summary line under the fields.
const rangePicked = computed(() => parseClock(rangeStart.value) !== null || parseClock(rangeEnd.value) !== null)
const rangeFrom = computed(() => parseClock(rangeStart.value) || 0)
const rangeTo = computed(() => parseClock(rangeEnd.value) ?? rangeFrom.value + maxS.value)

const router = useRouter()
const upload = useUploadStore()
const fileInput = ref(null)
const dragging = ref(false)
onMounted(() => upload.loadEnabled())

function formatBytes(n) {
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(1)} GB`
  return `${(n / 1024 ** 2).toFixed(1)} MB`
}

const uploadStats = computed(() => {
  const pct = `${Math.floor(upload.percent)}%`
  return upload.bytesPerSecond ? `${pct} · ${formatBytes(upload.bytesPerSecond)}/s` : pct
})

async function startUpload(file) {
  if (!file || upload.active) return
  generateError.value = null
  if (rankingProblem.value) {
    generateError.value = rankingProblem.value
    return
  }
  const jobId = await upload.upload(file, language.value, options())
  if (jobId) router.push({ name: 'job', params: { id: jobId } })
}

function onPick(e) {
  const file = e.target.files?.[0]
  e.target.value = '' // so picking the same file again still fires change
  startUpload(file)
}

function onDragOver(e) {
  if (!upload.enabled || upload.active) return
  if (e.dataTransfer?.types?.includes('Files')) dragging.value = true
}

function onDrop(e) {
  dragging.value = false
  if (!upload.enabled) return
  startUpload(e.dataTransfer?.files?.[0])
}
</script>

<style scoped>
.hero { text-align: center; max-width: 720px; margin: 0 auto; padding: 40px 0 48px; }
.hero-title { font-size: 28px; font-weight: 600; letter-spacing: -0.01em; line-height: 1.25; margin: 0; }
.hero-sub { font-size: 14.5px; color: var(--ink-soft); margin: 12px auto 0; max-width: 480px; line-height: 1.5; }

.hero-form {
  margin: 32px auto 0; max-width: 620px; text-align: left;
  background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-card);
  padding: 16px; display: flex; flex-direction: column; gap: 14px;
}
.hero-input { width: 100%; }
.mode-row { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.mode-hint { font-size: 12.5px; }
.link-field { position: relative; }
.link-field .hero-input { padding-right: 132px; }
.link-badge { position: absolute; right: 10px; top: 50%; transform: translateY(-50%); pointer-events: none; }
.source-note { min-height: 0; font-size: 12.5px; }
.source-note p { margin: 0; }
.source-title { color: var(--ink); font-weight: 600; }
.range-row { display: flex; flex-direction: column; gap: 8px; padding-top: 2px; }
.range-fields { display: flex; gap: 12px; flex-wrap: wrap; }
.range-field { display: flex; align-items: center; gap: 8px; font-size: 12.5px; }
.range-input { width: 120px; text-align: center; }
.hero-controls { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.eyebrow { margin: 0 0 10px; font-size: 12px; font-weight: 600; letter-spacing: .08em; text-transform: uppercase; color: var(--accent-text); }
.hero-options { display: flex; flex-direction: column; gap: 14px; margin-top: 6px; padding-top: 14px; border-top: 1px solid var(--border); }
.option-group { display: flex; flex-direction: column; gap: 8px; }
.option-label { font-size: 12.5px; font-weight: 600; color: var(--ink-soft); }
.option-hint { font-size: 12px; }
.hero-error { max-width: 560px; margin: 12px auto 0; text-align: left; }
.hero-form { transition: border-color var(--ease), background var(--ease); }
.drop-target { border-color: var(--accent); border-style: dashed; background: var(--accent-soft); }
.upload-cta { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding-top: 12px; border-top: 1px solid var(--border); }
.upload-hint { font-size: 12.5px; }
.upload-row { display: flex; flex-direction: column; gap: 8px; padding-top: 12px; border-top: 1px solid var(--border); }
.upload-head { display: flex; align-items: center; gap: 10px; min-width: 0; }
.upload-name { flex: 1; min-width: 0; font-size: 13.5px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.upload-stats { font-size: 12.5px; color: var(--ink-soft); flex-shrink: 0; }
.progress-bar { height: 4px; border-radius: 2px; background: var(--border); overflow: hidden; }
.progress-bar-fill { height: 100%; background: var(--accent); transition: width 300ms ease-out; }
.visually-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }

.recent { margin-top: 56px; padding-top: 32px; border-top: 1px solid var(--border); }
.section-head { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 16px; }
.state-msg { padding: 24px 0; }
.grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 20px; }

@media (max-width: 1024px) { .grid { grid-template-columns: repeat(2, 1fr); } }
@media (max-width: 640px) { .grid { grid-template-columns: 1fr; } }
@media (max-width: 480px) {
  .hero-title { font-size: 22px; }
  .hero-controls { flex-direction: column; align-items: stretch; }
  .hero-controls .segmented { justify-content: center; }
}
</style>
