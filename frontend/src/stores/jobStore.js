import { defineStore } from 'pinia'
import {
  apiErrorMessage, clipDownloadUrl, createJob, getHealth, getJobStatus, getRender,
  saveCaptions as apiSaveCaptions, resetCaptions as apiResetCaptions,
  retrySelection as apiRetrySelection, saveClipStyle, startRender,
  saveBounds as apiSaveBounds, resetBounds as apiResetBounds,
  swapClip as apiSwapClip, regenerateClip as apiRegenerateClip,
  saveRanking as apiSaveRanking, renderRanking as apiRenderRanking,
  saveCampaign as apiSaveCampaign, getAlternatives as apiGetAlternatives, replaceClip as apiReplaceClip, undoClip as apiUndoClip,
} from '../services/highlyteApi'
import { layoutAllowed } from '../utils/clipStyle'
import { toClipTime } from '@renderer/lib/timeline'
import { emptyCampaign } from '../utils/campaigns'

const POLL_INTERVAL_MS = 1000
const RENDER_POLL_MS = 2000
const STYLE_SAVE_DELAY_MS = 500
const BOUNDS_SAVE_DELAY_MS = 500
const CAMPAIGN_SAVE_DELAY_MS = 600

// Debounced saves waiting to go out, and saves already in flight, per clip.
// Kept outside Pinia state: they are bookkeeping, not something to render.
const queuedStyles = new Map() // clipId -> style to save when the timer fires
const queuedBounds = new Map() // clipId -> {start, end} to save when the timer fires
const styleSaves = new Map() // clipId -> Promise<void> of the save in flight
const boundsSaves = new Map() // clipId -> Promise<string|null> (error message or null)
// clipId -> true if the clip's most recent style/bounds save errored.
// Cleared as soon as a new save is queued for that clip (the user editing
// again clears the warning), set in the existing error paths below.
const failedSaves = new Map()

// The export bar's extra shapes that differ from the clip's own.
function extraShapes(clip, shapes) {
  const own = clip.style?.aspect || '9:16'
  return shapes.filter(a => a !== own)
}

function track(saves, clipId, promise, onChange) {
  const p = promise.finally(() => {
    if (saves.get(clipId) === p) saves.delete(clipId)
    onChange?.()
  })
  saves.set(clipId, p)
  onChange?.()
  return p
}

const RANKING_SAVE_DELAY_MS = 600
const RANKING_RENDER_POLL_MS = 2000

export const useJobStore = defineStore('job', {
  state: () => ({
    currentJobId: null,
    job: null,
    selected: {}, // clipId -> bool
    error: null,
    polling: false,
    _timer: null,
    // clipId -> render {id, status, progress, error, downloadUrl} for the
    // clip in its own shape; `${clipId}@${aspect}` for an extra shape.
    renders: {},
    // Extra shapes the export bar renders every selected clip in, besides
    // its own (aspect ids, see utils/clipStyle ASPECTS).
    exportShapes: [],
    renderingEnabled: false,
    _renderTimer: null,
    _styleTimers: {},
    _boundsTimers: {},
    _revisions: {},
    editingClipId: null,
    // The one clip card with a live Player; the rest show a poster. Every
    // Player preloads its whole source segment (several video elements
    // each), so mounting one per card made every clip compete for bandwidth.
    previewClipId: null,
    captionDrafts: {},
    // The campaign as edited here, ahead of the debounced save (a status
    // poll must not put the server's older copy back). Null when unedited.
    campaignDraft: null,
    // The export queue drawer (ExportQueue.vue) is open.
    queueOpen: false,
    campaignSaving: false,
    campaignError: null,
    // Ranking videos: the editor's changes ahead of the debounced save (a
    // RankingEdit, see backend main.py), the save's state, and the whole
    // countdown's export {id, status, progress, error, downloadUrl}.
    rankingDraft: null,
    rankingSaving: false,
    rankingError: null,
    rankingRender: null,
    _rankingTimer: null,
    _rankingRenderTimer: null,
    _campaignTimer: null,
    // Bumped on every change to the module-level save-tracking maps below, so
    // `savingClip` (a getter over those non-reactive Maps) re-evaluates.
    _saveActivityTick: 0,
  }),
  getters: {
    clips: (state) => state.job?.clips || [],
    campaign: (state) => ({ ...emptyCampaign(), ...(state.campaignDraft || state.job?.campaign || {}) }),
    selectedCount: (state) => Object.values(state.selected).filter(Boolean).length,
    allSelected: (state) => {
      const clips = state.job?.clips || []
      return clips.length > 0 && clips.every(c => state.selected[c.id])
    },
    isProcessing: (state) => !!state.job && !['done', 'error', 'selection_failed'].includes(state.job.status),
    isDone: (state) => state.job?.status === 'done',
    selectionFailed: (state) => state.job?.status === 'selection_failed',
    progress: (state) => state.job?.progress || {},
    // Every render an export of the selected clips is made of, in order:
    // each clip in its own shape, then in each extra shape it doesn't
    // already have.
    selectedRenders: (state) => (state.job?.clips || [])
      .filter(c => state.selected[c.id])
      .flatMap(c => [c.id, ...extraShapes(c, state.exportShapes).map(a => `${c.id}@${a}`)])
      .map(key => state.renders[key])
      .filter(Boolean),
    expectedRenderCount: (state) => (state.job?.clips || [])
      .filter(c => state.selected[c.id])
      .reduce((n, c) => n + 1 + extraShapes(c, state.exportShapes).length, 0),
    // Whether a style or trim save is queued (debounced) or in flight for
    // this clip. Additive: read-only over the existing save-tracking maps,
    // it doesn't change save behaviour.
    savingClip: (state) => (clipId) => {
      state._saveActivityTick // register the reactive dependency
      return queuedStyles.has(clipId) || queuedBounds.has(clipId) || styleSaves.has(clipId) || boundsSaves.has(clipId)
    },
    // Whether the clip's most recent style/bounds save (not counting one
    // queued since) ended in an error.
    clipSaveFailed: (state) => (clipId) => {
      state._saveActivityTick // register the reactive dependency
      return !!failedSaves.get(clipId)
    },
  },
  actions: {
    async submitUrl(url, language = 'hinglish', opts = {}) {
      this.error = null
      const { job_id } = await createJob(url, language, opts)
      return this.openNewJob(job_id)
    },
    // A job just created (from a link or an upload) becomes the current one.
    openNewJob(job_id) {
      this.error = null
      this.currentJobId = job_id
      this.job = null
      this.selected = {}
      this.renders = {}
      this._revisions = {}
      this.editingClipId = null
      this.previewClipId = null
      this.captionDrafts = {}
      this.resetCampaignDraft()
      this.clearSaveTracking()
      this.startPolling()
      return job_id
    },
    // The ranking as the editor shows it: the server's copy with any unsaved
    // edits on top.
    rankingSettings() {
      const server = this.job?.ranking
      if (!server) return null
      const d = this.rankingDraft
      if (!d) return server
      return { ...server, ...d, labels: { ...server.labels, ...(d.labels || {}) } }
    },
    updateRanking(patch) {
      const cur = this.rankingDraft || {}
      const next = { ...cur, ...patch }
      if (patch.labels) next.labels = { ...(cur.labels || {}), ...patch.labels }
      this.rankingDraft = next
      this.rankingError = null
      clearTimeout(this._rankingTimer)
      const jobId = this.currentJobId
      this._rankingTimer = setTimeout(() => this._saveRanking(jobId), RANKING_SAVE_DELAY_MS)
    },
    async _saveRanking(jobId) {
      const body = this.rankingDraft
      if (!body || this.currentJobId !== jobId) return
      const sent = JSON.stringify(body)
      this.rankingSaving = true
      try {
        const res = await apiSaveRanking(jobId, body)
        if (this.currentJobId !== jobId || !this.job) return
        this.job.ranking = res
        if (JSON.stringify(this.rankingDraft) === sent) this.rankingDraft = null
      } catch (e) {
        this.rankingError = apiErrorMessage(e, 'Failed to save the ranking')
      } finally {
        this.rankingSaving = false
      }
    },
    // Save any unsaved edits and render the countdown as one video.
    async renderRanking() {
      const jobId = this.currentJobId
      if (!jobId) return
      clearTimeout(this._rankingTimer)
      clearTimeout(this._rankingRenderTimer)
      const body = this.rankingDraft
      const sent = JSON.stringify(body)
      this.rankingError = null
      this.rankingRender = { status: 'queued', progress: 0 }
      try {
        const res = await apiRenderRanking(jobId, body)
        if (this.currentJobId !== jobId) return
        if (JSON.stringify(this.rankingDraft) === sent) this.rankingDraft = null
        this.rankingRender = res
        this._pollRankingRender(jobId, res.id)
      } catch (e) {
        this.rankingRender = null
        this.rankingError = apiErrorMessage(e, 'Could not start the export.')
      }
    },
    _pollRankingRender(jobId, renderId) {
      clearTimeout(this._rankingRenderTimer)
      const r = this.rankingRender
      if (!r || r.id !== renderId || r.status === 'done' || r.status === 'error') return
      this._rankingRenderTimer = setTimeout(async () => {
        if (this.currentJobId !== jobId) return
        try {
          const next = await getRender(renderId)
          if (this.currentJobId !== jobId || this.rankingRender?.id !== renderId) return
          this.rankingRender = next
        } catch (e) {
          this.rankingRender = { ...this.rankingRender, status: 'error', error: apiErrorMessage(e, 'Lost track of the export.') }
          return
        }
        this._pollRankingRender(jobId, renderId)
      }, RANKING_RENDER_POLL_MS)
    },
    // A new project is opening: drop the old one's ranking edits and export.
    resetRanking() {
      clearTimeout(this._rankingTimer)
      clearTimeout(this._rankingRenderTimer)
      this.rankingDraft = null
      this.rankingSaving = false
      this.rankingError = null
      this.rankingRender = null
    },
    async refresh() {
      if (!this.currentJobId) return
      // Captured before the await: if the project changes while this
      // request is in flight, a late response for the old id must not
      // overwrite the job the user has since switched to.
      const id = this.currentJobId
      try {
        const data = await getJobStatus(id)
        if (this.currentJobId !== id) return
        // The Player needs an absolute URL; the API returns its own path.
        for (const c of data.clips || []) {
          if (c.spec?.source?.url?.startsWith('/')) c.spec.source.url = clipDownloadUrl(c.spec.source.url)
          if (c.thumbUrl?.startsWith('/')) c.thumbUrl = clipDownloadUrl(c.thumbUrl)
        }
        this.job = data
        if (data.status === 'error') {
          this.error = data.error
          this.stopPolling()
        } else if (data.status === 'selection_failed') {
          this.stopPolling()
        } else if (data.status === 'done') {
          for (const c of data.clips) {
            if (!(c.id in this.selected)) this.selected[c.id] = true
            if (this._revisions[c.id] !== undefined && this._revisions[c.id] !== c.revision) {
              this._dropRenders(c.id)
            }
            this._revisions[c.id] = c.revision
          }
          if (!data.clips.some(c => c.pendingAction)) this.stopPolling()
        }
      } catch (e) {
        this.error = e?.message || 'Failed to fetch job status'
        this.stopPolling()
      }
    },
    startPolling() {
      this.stopPolling()
      this.polling = true
      this.refresh()
      this._timer = setInterval(() => this.refresh(), POLL_INTERVAL_MS)
    },
    stopPolling() {
      this.polling = false
      if (this._timer) {
        clearInterval(this._timer)
        this._timer = null
      }
    },
    async retrySelection({ partial = false } = {}) {
      if (!this.currentJobId) return
      this.error = null
      try {
        await apiRetrySelection(this.currentJobId, { partial })
        this.startPolling()
      } catch (e) {
        this.error = apiErrorMessage(e, 'Could not retry clip selection.')
      }
    },
    toggleClip(clipId) {
      this.selected[clipId] = !this.selected[clipId]
    },
    openEditor(clipId) {
      // Switching to a different clip must not carry the previous clip's
      // unsaved caption draft along: its preview would keep showing stale
      // text, and a Save on the new clip would never touch it again.
      if (this.editingClipId && this.editingClipId !== clipId) delete this.captionDrafts[this.editingClipId]
      this.editingClipId = clipId
      this.previewClipId = clipId
    },
    showPreview(clipId) {
      this.previewClipId = clipId
    },
    closeEditor() {
      if (this.editingClipId) delete this.captionDrafts[this.editingClipId]
      this.editingClipId = null
    },
    // The caption editor's unsaved text, so the clip's card preview can
    // show it live while the editor sits in the side panel.
    setCaptionDraft(clipId, words) {
      if (words) this.captionDrafts[clipId] = words
      else delete this.captionDrafts[clipId]
    },
    toggleSelectAll() {
      const target = !this.allSelected
      for (const c of this.clips) this.selected[c.id] = target
    },
    async loadHealth() {
      try {
        this.renderingEnabled = !!(await getHealth()).rendering
      } catch {
        this.renderingEnabled = false
      }
    },
    updateStyle(clipId, patch) {
      const clip = this.clips.find(c => c.id === clipId)
      if (!clip) return
      clip.style = { ...clip.style, ...patch }
      // Saving is debounced so typing in the hook title isn't a request per key.
      clearTimeout(this._styleTimers[clipId])
      queuedStyles.set(clipId, clip.style)
      failedSaves.delete(clipId)
      this._bumpSaveActivity()
      this._styleTimers[clipId] = setTimeout(() => this._saveStyleNow(clipId), STYLE_SAVE_DELAY_MS)
    },
    // Sends a queued style save right away (if any) and waits for it and for
    // any style save already in flight, so a following request sees it.
    _saveStyleNow(clipId) {
      clearTimeout(this._styleTimers[clipId])
      delete this._styleTimers[clipId]
      const style = queuedStyles.get(clipId)
      if (style === undefined) return styleSaves.get(clipId) || Promise.resolve()
      queuedStyles.delete(clipId)
      this._bumpSaveActivity()
      return track(styleSaves, clipId, saveClipStyle(clipId, style).then(() => {}, e => {
        this.error = e?.response?.data?.detail || 'Failed to save clip style'
        failedSaves.set(clipId, true)
      }), () => this._bumpSaveActivity())
    },
    // Same for the trim; resolves to an error message, or null once saved.
    _saveBoundsNow(clipId) {
      clearTimeout(this._boundsTimers[clipId])
      delete this._boundsTimers[clipId]
      const bounds = queuedBounds.get(clipId)
      if (bounds === undefined) return boundsSaves.get(clipId) || Promise.resolve(null)
      queuedBounds.delete(clipId)
      this._bumpSaveActivity()
      return track(boundsSaves, clipId, apiSaveBounds(clipId, bounds).then(() => null, e => {
        const message = apiErrorMessage(e, 'Failed to save the trim')
        this.error = message
        failedSaves.set(clipId, true)
        return message
      }), () => this._bumpSaveActivity())
    },
    // Drops a queued trim save without sending it.
    _cancelBounds(clipId) {
      clearTimeout(this._boundsTimers[clipId])
      delete this._boundsTimers[clipId]
      if (queuedBounds.delete(clipId)) this._bumpSaveActivity()
    },
    // Bumps the reactive counter `savingClip` depends on, so it re-evaluates
    // after a change to the (non-reactive) save-tracking maps above.
    _bumpSaveActivity() {
      this._saveActivityTick++
    },
    // Clears the module-level failedSaves bookkeeping (and bumps the tick so
    // `clipSaveFailed` re-evaluates) whenever a new job is loaded or the
    // store is reset: those clip ids are about to be replaced or discarded,
    // so a stale "not saved" warning must not survive onto the next job or
    // the next signed-in account. Mirrors where editingClipId/captionDrafts
    // are reset (submitUrl here, startForId in JobView.vue, $reset from
    // TopBar.vue's logout).
    clearSaveTracking() {
      failedSaves.clear()
      this._bumpSaveActivity()
    },
    // Applies one style to every clip that has a vertical preview. A layout
    // a clip can't use (a face layout with no faces found) falls back to
    // that clip's automatic layout. Hook title text stays per clip.
    applyStyleToAll(patch) {
      let changed = 0
      for (const clip of this.clips) {
        if (!clip.spec) continue
        const clipPatch = { ...patch }
        const clipTimeReframe = toClipTime(clip.spec).reframe
        if ('layout' in clipPatch && !layoutAllowed(clipPatch.layout, clipTimeReframe)) {
          clipPatch.layout = clipTimeReframe.auto
        }
        this.updateStyle(clip.id, clipPatch)
        changed++
      }
      return changed
    },
    async saveCaptions(clipId, words) {
      const clip = this.clips.find(c => c.id === clipId)
      if (!clip) return
      const res = await apiSaveCaptions(clipId, words)
      clip.spec = { ...clip.spec, words: res.words }
      clip.captionsEdited = res.captionsEdited
      clip.actionError = null
      // Any existing render was made with the old text; don't offer it.
      this._dropRenders(clipId)
    },
    async resetCaptions(clipId) {
      const clip = this.clips.find(c => c.id === clipId)
      if (!clip) return
      const res = await apiResetCaptions(clipId)
      clip.spec = { ...clip.spec, words: res.words }
      clip.captionsEdited = res.captionsEdited
      clip.actionError = null
      this._dropRenders(clipId)
    },
    updateBounds(clipId, bounds) {
      const clip = this.clips.find(c => c.id === clipId)
      if (!clip) return
      clip.spec = { ...clip.spec, ...bounds }
      clip.boundsEdited = true
      clip.actionError = null
      this._dropRenders(clipId)
      clearTimeout(this._boundsTimers[clipId])
      queuedBounds.set(clipId, bounds)
      failedSaves.delete(clipId)
      this._bumpSaveActivity()
      this._boundsTimers[clipId] = setTimeout(() => this._saveBoundsNow(clipId), BOUNDS_SAVE_DELAY_MS)
    },
    async resetBounds(clipId) {
      const clip = this.clips.find(c => c.id === clipId)
      if (!clip) return
      // A nudge still waiting to be saved would otherwise land after the
      // reset and trim the clip again; one already in flight must finish
      // first for the same reason.
      this._cancelBounds(clipId)
      await boundsSaves.get(clipId)
      try {
        const res = await apiResetBounds(clipId)
        clip.spec = { ...clip.spec, start: res.start, end: res.end }
        clip.boundsEdited = res.boundsEdited
        this._dropRenders(clipId)
      } catch (e) {
        this.error = apiErrorMessage(e, 'Failed to reset the trim')
      }
    },
    async swapClip(clipId) {
      const clip = this.clips.find(c => c.id === clipId)
      if (!clip) return
      clip.actionError = null
      await this._beforeReplace(clipId)
      try {
        const res = await apiSwapClip(clipId)
        clip.pendingAction = res.pendingAction
        this.startPolling()
      } catch (e) {
        clip.actionError = apiErrorMessage(e, 'Failed to swap this clip')
      }
    },
    async regenerateClip(clipId) {
      const clip = this.clips.find(c => c.id === clipId)
      if (!clip) return
      clip.actionError = null
      await this._beforeReplace(clipId)
      try {
        const res = await apiRegenerateClip(clipId)
        clip.pendingAction = res.pendingAction
        this.startPolling()
      } catch (e) {
        clip.actionError = apiErrorMessage(e, 'Failed to regenerate this clip')
      }
    },
    // Change the project's campaign (preset, disclosure, hashtags, or one
    // clip's post caption: { captions: { [clipId]: text } }); saved shortly.
    updateCampaign(patch) {
      const cur = this.campaign
      const next = { ...cur, ...patch, captions: { ...cur.captions, ...(patch.captions || {}) } }
      this.campaignDraft = next
      this.campaignError = null
      clearTimeout(this._campaignTimer)
      const jobId = this.currentJobId
      this._campaignTimer = setTimeout(async () => {
        const body = this.campaignDraft
        if (!body || this.currentJobId !== jobId) return
        this.campaignSaving = true
        try {
          const res = await apiSaveCampaign(jobId, body)
          if (this.currentJobId !== jobId || !this.job) return
          this.job.campaign = res.campaign
          this.job.lengthLimits = res.lengthLimits
          if (JSON.stringify(this.campaignDraft) === JSON.stringify(res.campaign)) this.campaignDraft = null
        } catch (e) {
          this.campaignError = apiErrorMessage(e, 'Failed to save the campaign')
        } finally {
          this.campaignSaving = false
        }
      }, CAMPAIGN_SAVE_DELAY_MS)
    },
    // A new project is opening: drop the old one's unsaved campaign edit.
    resetCampaignDraft() {
      clearTimeout(this._campaignTimer)
      this.campaignDraft = null
      this.campaignError = null
    },
    // The Replace panel's list; throws so the panel can show the error.
    async getAlternatives(clipId) {
      return apiGetAlternatives(clipId)
    },
    // Swap in the picked moment. The clip keeps its look and edits that
    // still fit; the old version can be put back with undoClip.
    async replaceClip(clipId, moment) {
      const clip = this.clips.find(c => c.id === clipId)
      if (!clip) return false
      clip.actionError = null
      await this._beforeReplace(clipId)
      try {
        const res = await apiReplaceClip(clipId, moment)
        clip.pendingAction = res.pendingAction
        this.startPolling()
        return true
      } catch (e) {
        clip.actionError = apiErrorMessage(e, 'Failed to replace this clip')
        return false
      }
    },
    async undoClip(clipId) {
      const clip = this.clips.find(c => c.id === clipId)
      if (!clip) return false
      clip.actionError = null
      await this._beforeReplace(clipId)
      try {
        await apiUndoClip(clipId)
        this._dropRenders(clipId)
        delete this.captionDrafts[clipId]
        await this.refresh()
        return true
      } catch (e) {
        clip.actionError = apiErrorMessage(e, 'Failed to undo')
        return false
      }
    },
    // Before Swap/Regenerate: the clip is about to be replaced, so a queued
    // trim save is moot (cancel it), but a queued style change carries over
    // (preset, accent, caption position), so send it now rather than let it
    // hit the server mid-action and get a 409.
    async _beforeReplace(clipId) {
      this._cancelBounds(clipId)
      await this._saveStyleNow(clipId)
    },
    // Forget a clip's renders in every shape (its text, trim or revision
    // changed, so they no longer match).
    _dropRenders(clipId) {
      for (const key of Object.keys(this.renders)) {
        if (key === clipId || key.startsWith(`${clipId}@`)) delete this.renders[key]
      }
    },
    toggleExportShape(aspect) {
      this.exportShapes = this.exportShapes.includes(aspect)
        ? this.exportShapes.filter(a => a !== aspect)
        : [...this.exportShapes, aspect]
    },
    async exportSelected() {
      // A clip being replaced can't be rendered (the server says 409); it is
      // left out rather than shown as a failed render.
      const clips = this.clips.filter(c => this.selected[c.id] && c.spec && !c.pendingAction)
      for (const c of clips) await this._render(c)
      this._pollRenders()
    },
    async retryRender(clipId) {
      const clip = this.clips.find(c => c.id === clipId)
      if (!clip) return
      await this._render(clip)
      this._pollRenders()
    },
    async _render(clip) {
      // The server renders the bounds it has saved, so a nudge still waiting
      // in the debounce (or in flight) must land first, or Export made just
      // after a nudge would render the old trim.
      await this._saveStyleNow(clip.id)
      const boundsError = await this._saveBoundsNow(clip.id)
      if (boundsError) {
        this.renders[clip.id] = { status: 'error', error: boundsError }
        return
      }
      // A status poll may have replaced the clip object while we waited.
      const current = this.clips.find(c => c.id === clip.id) || clip
      try {
        this.renders[clip.id] = await startRender(clip.id, current.style)
      } catch (e) {
        this.renders[clip.id] = { status: 'error', error: e?.response?.data?.detail || e.message }
      }
      // The same clip in each extra shape; its saved style stays as it is.
      for (const aspect of extraShapes(current, this.exportShapes)) {
        const key = `${clip.id}@${aspect}`
        try {
          this.renders[key] = await startRender(clip.id, { ...current.style, aspect }, { saveStyle: false })
        } catch (e) {
          this.renders[key] = { status: 'error', error: e?.response?.data?.detail || e.message }
        }
      }
    },
    _pollRenders() {
      if (this._renderTimer) return
      this._renderTimer = setInterval(async () => {
        const pending = Object.entries(this.renders).filter(([, r]) => r.id && ['queued', 'rendering'].includes(r.status))
        if (pending.length === 0) {
          clearInterval(this._renderTimer)
          this._renderTimer = null
          return
        }
        for (const [clipId, r] of pending) {
          try {
            this.renders[clipId] = await getRender(r.id)
          } catch {
            // transient; try again next tick
          }
        }
      }, RENDER_POLL_MS)
    },
  },
})
