<template>
  <div class="job-view">
    <div class="page">
      <div class="job-layout">
        <div class="job-main">
          <Transition name="fade">
            <div v-if="jobStore.error" class="danger-note">{{ jobStore.error }}</div>
          </Transition>

          <div v-if="!jobStore.job && !jobStore.error" class="job-skeleton" aria-busy="true">
            <span class="visually-hidden">Loading clips…</span>
            <div class="video-row-skeleton">
              <div class="thumb skeleton"></div>
              <div class="lines">
                <div class="bar text-80 skeleton"></div>
                <div class="bar text-40 skeleton"></div>
              </div>
            </div>
            <div class="clip-grid">
              <SkeletonCard v-for="i in 3" :key="i" variant="clip" />
            </div>
          </div>

          <VideoCard
            v-if="jobStore.job?.videoMeta"
            :meta="jobStore.job.videoMeta"
            :status-note="statusNote"
          />

          <ProcessingSteps v-if="jobStore.isProcessing" :status="jobStore.job.status" :progress="jobStore.progress" />
          <Transition name="fade">
            <p v-if="jobStore.job?.languageNote" class="subtle-note lang-note">{{ jobStore.job.languageNote }}</p>
          </Transition>

          <Transition name="fade">
            <div v-if="jobStore.selectionFailed" class="selection-failed card">
              <p class="sf-title">Clip selection didn't finish</p>
              <p class="sf-msg">{{ jobStore.job.error }}</p>
              <p class="sf-sub">
                The transcript is saved, so a retry skips the download and transcription<template v-if="paused">,
                and the {{ jobStore.job.selectionReport.windowsDone }} of {{ jobStore.job.selectionReport.windows }}
                parts already analysed aren't paid for again</template>.
              </p>
              <div class="sf-actions">
                <button class="btn btn-primary" :disabled="retrying" @click="onRetry()">
                  <BusyLabel :busy="retrying" :idle="paused ? 'Resume selection' : 'Retry selection'" busy-text="Retrying…" />
                </button>
                <button v-if="paused" class="btn btn-secondary" :disabled="retrying" @click="onRetry(true)">
                  Use the analysed part now
                </button>
              </div>
            </div>
          </Transition>

          <Transition name="fade">
            <p v-if="jobStore.isDone && jobStore.job?.selectionNote" class="subtle-note selection-note">{{ jobStore.job.selectionNote }}</p>
          </Transition>
          <SelectionReport v-if="jobStore.isDone" :report="jobStore.job?.selectionReport" />

          <RankingEditor v-if="jobStore.isDone && isRanking" />
          <ClipList v-else-if="jobStore.isDone" />
        </div>

        <ClipEditPanel v-if="jobStore.isDone" />
      </div>
    </div>

    <Transition name="export-slide">
      <ExportBar v-if="jobStore.isDone && !isRanking && !jobStore.editingClipId" />
    </Transition>
    <ExportQueue :open="jobStore.isDone && !isRanking && jobStore.queueOpen && !jobStore.editingClipId" @close="jobStore.queueOpen = false" />
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useJobStore } from '../stores/jobStore'
import VideoCard from '../components/VideoCard.vue'
import ProcessingSteps from '../components/ProcessingSteps.vue'
import ClipList from '../components/ClipList.vue'
import ExportBar from '../components/ExportBar.vue'
import ClipEditPanel from '../components/ClipEditPanel.vue'
import ExportQueue from '../components/ExportQueue.vue'
import SkeletonCard from '../components/ui/SkeletonCard.vue'
import BusyLabel from '../components/ui/BusyLabel.vue'
import SelectionReport from '../components/SelectionReport.vue'
import RankingEditor from '../components/RankingEditor.vue'

const props = defineProps({ id: { type: String, required: true } })
const jobStore = useJobStore()

const STATUS_NOTES = {
  queued: 'Queued…',
  transcribing: 'Transcribing episode…',
  analyzing: 'Analyzing for highlights…',
  preparing: 'Preparing clips…',
  done: null,
  error: 'Something went wrong',
  selection_failed: 'Clip selection needs a retry',
}

const isRanking = computed(() => jobStore.job?.mode === 'ranking')

const statusNote = computed(() => {
  const status = jobStore.job?.status
  if (status === 'done' && isRanking.value) return 'Processed · ' + jobStore.clips.length + ' moments ranked'
  if (status === 'done') return `Processed · ${jobStore.clips.length} highlights found`
  return STATUS_NOTES[status] || ''
})

const paused = computed(() => !!jobStore.job?.selectionReport?.paused)
const retrying = ref(false)
async function onRetry(partial = false) {
  retrying.value = true
  try {
    await jobStore.retrySelection({ partial })
  } finally {
    retrying.value = false
  }
}

function startForId(id) {
  jobStore.currentJobId = id
  jobStore.job = null
  // Matches submitUrl's reset so switching projects doesn't carry over the
  // previous project's error banner, clip selection, or render state.
  jobStore.error = null
  jobStore.selected = {}
  jobStore.renders = {}
  jobStore.editingClipId = null
  jobStore.previewClipId = null
  jobStore.captionDrafts = {}
  jobStore.resetCampaignDraft()
  jobStore.resetRanking()
  jobStore.queueOpen = false
  jobStore.clearSaveTracking()
  jobStore.startPolling()
}

onMounted(() => {
  jobStore.loadHealth()
  startForId(props.id)
})
onUnmounted(() => {
  jobStore.stopPolling()
  jobStore.closeEditor()
})
// App.vue keys <router-view> by route.path, so a job-id change now remounts
// this component (onMounted re-runs startForId) instead of updating props.id
// in place; this watcher no longer fires but is kept as a harmless fallback
// in case that keying strategy ever changes.
watch(() => props.id, (newId) => startForId(newId))
</script>

<style scoped>
.danger-note { margin-bottom: 24px; }
.lang-note { margin: 12px 0 0; display: inline-block; }
.selection-failed {
  margin-top: 24px; padding: 20px;
  display: flex; flex-direction: column; gap: 6px; align-items: flex-start;
}
.sf-title { margin: 0; font-size: 15px; font-weight: 600; color: var(--ink); }
.sf-msg { margin: 0; font-size: 14px; color: var(--ink-soft); }
.sf-sub { margin: 0 0 8px; font-size: 12.5px; color: var(--ink-faint); }
.sf-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.selection-note { margin: 0 0 32px; display: inline-block; }
.job-layout { display: flex; }
.job-main { flex: 1; min-width: 0; }

.visually-hidden {
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
  overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0;
}
.job-skeleton { margin-bottom: 24px; }
.video-row-skeleton { display: flex; align-items: center; gap: 12px; margin-bottom: 24px; }
.video-row-skeleton .thumb { width: 80px; height: 45px; flex-shrink: 0; }
.video-row-skeleton .lines { flex: 1; display: flex; flex-direction: column; gap: 8px; }
.video-row-skeleton .bar { height: 14px; border-radius: 6px; }
.video-row-skeleton .text-80 { width: 80%; max-width: 360px; }
.video-row-skeleton .text-40 { width: 40%; max-width: 180px; }
/* Mirrors ClipList's .clip-grid so the loading skeleton lines up with the
   real board that replaces it once the first status arrives. */
.clip-grid { display: grid; gap: 16px; grid-template-columns: repeat(auto-fill, minmax(min(100%, 440px), 1fr)); }
</style>
