import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useJobStore } from '../stores/jobStore'
import { CAMPAIGN_OPTIONS } from '../utils/campaigns'
import { detectSource, formatClock, parseClock, rangeProblem } from '../utils/sources'
import { apiErrorMessage, inspectSource } from '../services/highlyteApi'

// The language spoken in the video; the server checks it against the audio.
export const LANGUAGES = [
  { value: 'hinglish', label: 'Hinglish' },
  { value: 'english', label: 'English' },
]

// What kind of video it is: picks the clip finder's guidance. "Auto"
// guesses from the title and channel.
export const CONTENT_TYPES = [
  { value: 'auto', label: 'Auto', hint: 'Guess from the title' },
  { value: 'podcast', label: 'Podcast', hint: 'Interviews, conversations' },
  { value: 'stream', label: 'Stream / gaming', hint: 'Reactions, facecam layout' },
  { value: 'talk', label: 'Talk', hint: 'Lectures, explainers' },
  { value: 'other', label: 'Other', hint: '' },
]

// Matches the server's HIGHLYTE_MAX_SOURCE_S default until it tells us.
const DEFAULT_MAX_S = 7200

export const CLIP_LENGTHS = [
  { value: 'short', label: 'Short (15–35 s)' },
  { value: 'standard', label: 'Standard (20–45 s)' },
  { value: 'long', label: 'Long (35–60 s)' },
]

// What to make: separate clips, or one "Top N" ranking video of the best
// moments for a theme (backend pipeline/ranking.py).
export const MODES = [
  { value: 'clips', label: 'Clips', hint: 'Separate captioned clips' },
  { value: 'ranking', label: 'Ranking video', hint: 'One Top N countdown of the best moments' },
]

export const RANKING_THEMES = [
  { value: 'oops', label: 'Oops / fails', hint: 'Fails, accidents, things going wrong' },
  { value: 'funniest', label: 'Funniest', hint: 'Jokes that land, people losing it' },
  { value: 'craziest', label: 'Craziest', hint: 'Shocking, unbelievable moments' },
  { value: 'satisfying', label: 'Most satisfying', hint: 'Perfect shots, clean wins' },
  { value: 'custom', label: 'Custom', hint: 'Describe the moments yourself' },
]

export const RANKING_COUNTS = [3, 4, 5, 6, 7, 8, 9, 10]

export const RANKING_SHAPES = [
  { value: '9:16', label: 'Vertical 9:16', hint: 'Shorts, TikTok, Reels' },
  { value: '16:9', label: 'Wide 16:9', hint: 'YouTube' },
]

// Paste a link, pick a language, start a job: shared by the top bar and the
// Home hero so both behave identically.
export function useGenerate() {
  const url = ref('')
  const language = ref('hinglish')
  const contentType = ref('auto')
  const clipLength = ref('standard')
  const campaign = ref('none')
  const mode = ref('clips')
  const rankingCount = ref(5)
  const rankingTheme = ref('oops')
  const rankingPrompt = ref('')
  const rankingAspect = ref('9:16')
  // The part of a long Twitch / Kick VOD to process ("1:30:00"); empty = all.
  const rangeStart = ref('')
  const rangeEnd = ref('')
  const submitting = ref(false)
  // Own error state so the Home hero never shows a stale jobStore.error left
  // behind by a different page (e.g. JobView never clears jobStore.error).
  const error = ref(null)
  const router = useRouter()
  const jobStore = useJobStore()

  // Which site the link is from, and (for Twitch / Kick VODs) what the server
  // says about it: title, length, whether a range is needed.
  const source = computed(() => detectSource(url.value))
  const isVod = computed(() => source.value?.kind === 'vod' && ['twitch', 'kick'].includes(source.value.platform))
  const probe = ref({ loading: false, info: null, error: '' })
  let probeTimer = null
  let probeSeq = 0

  watch(url, (value) => {
    clearTimeout(probeTimer)
    probeSeq++ // a reply for the previous link must not land on this one
    probe.value = { loading: false, info: null, error: '' }
    const src = detectSource(value)
    if (!src || src.error || !['twitch', 'kick'].includes(src.platform)) return
    // A Twitch or Kick link is a stream: guess that unless the user chose.
    if (contentType.value === 'auto') contentType.value = 'stream'
    const seq = ++probeSeq
    probe.value = { loading: true, info: null, error: '' }
    probeTimer = setTimeout(async () => {
      try {
        const info = await inspectSource(value.trim())
        if (seq === probeSeq) probe.value = { loading: false, info, error: '' }
      } catch (e) {
        if (seq === probeSeq) probe.value = { loading: false, info: null, error: apiErrorMessage(e, "Couldn't read that link") }
      }
    }, 600)
  })

  const maxS = computed(() => probe.value.info?.maxS || DEFAULT_MAX_S)
  const needsRange = computed(() => !!probe.value.info?.needsRange)
  // Why the link or range can't be used yet ('' when fine).
  const sourceProblem = computed(() => {
    if (source.value?.error) return source.value.error
    if (probe.value.error) return probe.value.error
    if (!isVod.value) return ''
    const range = rangeProblem(rangeStart.value, rangeEnd.value, maxS.value, probe.value.info?.duration || null)
    if (range) return range
    if (needsRange.value && parseClock(rangeStart.value) === null && parseClock(rangeEnd.value) === null) {
      return `This VOD is ${formatClock(probe.value.info.duration)} long: pick the part to clip (up to ${formatClock(maxS.value)}).`
    }
    return ''
  })
  // A custom ranking theme needs its description.
  const rankingProblem = computed(() => (mode.value === 'ranking' && rankingTheme.value === 'custom' && !rankingPrompt.value.trim()
    ? 'Describe the moments to rank, e.g. "times someone gets soaked".' : ''))
  const canGenerate = computed(() => !!url.value.trim() && !sourceProblem.value && !probe.value.loading && !rankingProblem.value)

  async function onGenerate() {
    if (!url.value || submitting.value) return
    if (sourceProblem.value || rankingProblem.value) {
      error.value = sourceProblem.value || rankingProblem.value
      return
    }
    submitting.value = true
    error.value = null
    try {
      const jobId = await jobStore.submitUrl(url.value, language.value, options())
      router.push({ name: 'job', params: { id: jobId } })
    } catch (e) {
      const message = e?.message || 'Failed to start job'
      error.value = message
      jobStore.error = message
    } finally {
      submitting.value = false
    }
  }

  function options() {
    const out = { contentType: contentType.value, clipLength: clipLength.value, campaign: campaign.value }
    if (mode.value === 'ranking') {
      out.mode = 'ranking'
      out.campaign = 'none'
      out.ranking = {
        count: rankingCount.value, theme: rankingTheme.value, aspect: rankingAspect.value,
        prompt: rankingPrompt.value.trim() || null,
      }
    }
    if (isVod.value) {
      const start = parseClock(rangeStart.value)
      const end = parseClock(rangeEnd.value)
      if (start !== null) out.rangeStart = start
      if (end !== null) out.rangeEnd = end
    }
    return out
  }

  return {
    url, language, contentType, clipLength, campaign, options, submitting, error,
    mode, rankingCount, rankingTheme, rankingPrompt, rankingAspect, rankingProblem,
    MODES, RANKING_THEMES, RANKING_COUNTS, RANKING_SHAPES,
    rangeStart, rangeEnd, source, isVod, probe, maxS, needsRange, sourceProblem, canGenerate,
    LANGUAGES, CONTENT_TYPES, CLIP_LENGTHS, CAMPAIGN_OPTIONS, onGenerate,
  }
}
