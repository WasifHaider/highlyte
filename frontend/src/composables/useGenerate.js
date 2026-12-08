import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { useJobStore } from '../stores/jobStore'

// The language spoken in the video; the server checks it against the audio.
export const LANGUAGES = [
  { value: 'hinglish', label: 'Hinglish' },
  { value: 'english', label: 'English' },
]

// What kind of video it is: picks the clip finder's guidance. "Auto"
// guesses from the title and channel.
export const CONTENT_TYPES = [
  { value: 'auto', label: 'Auto' },
  { value: 'podcast', label: 'Podcast' },
  { value: 'stream', label: 'Stream / gaming' },
  { value: 'talk', label: 'Talk' },
  { value: 'other', label: 'Other' },
]

export const CLIP_LENGTHS = [
  { value: 'short', label: 'Short (15–35 s)' },
  { value: 'standard', label: 'Standard (20–45 s)' },
  { value: 'long', label: 'Long (35–60 s)' },
]

// Paste a link, pick a language, start a job: shared by the top bar and the
// Home hero so both behave identically.
export function useGenerate() {
  const url = ref('')
  const language = ref('hinglish')
  const contentType = ref('auto')
  const clipLength = ref('standard')
  const submitting = ref(false)
  // Own error state so the Home hero never shows a stale jobStore.error left
  // behind by a different page (e.g. JobView never clears jobStore.error).
  const error = ref(null)
  const router = useRouter()
  const jobStore = useJobStore()

  async function onGenerate() {
    if (!url.value || submitting.value) return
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
    return { contentType: contentType.value, clipLength: clipLength.value }
  }

  return { url, language, contentType, clipLength, options, submitting, error, LANGUAGES, CONTENT_TYPES, CLIP_LENGTHS, onGenerate }
}
