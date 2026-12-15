<template>
  <div class="captions-edit">
    <div class="captions-header">
      <span class="field-label">Captions</span>
      <span v-if="edited" class="status faint">Edited</span>
    </div>

    <Transition name="fade" mode="out-in">
      <div v-if="!open" key="closed" class="captions-toggle">
        <button class="btn btn-secondary btn-sm" @click="start">Edit captions</button>
        <button class="btn btn-secondary btn-sm" @click="startKeys">Key words</button>
        <button v-if="edited" class="btn btn-ghost btn-sm" :disabled="busy" @click="reset">Reset to original</button>
      </div>
      <div v-else-if="mode === 'keys'" key="keys" class="lines-wrap">
        <div class="keys-hint faint">Tap a word: <span class="lvl lvl-1">marked</span> → <span class="lvl lvl-2">key</span> → plain. Key words show bigger, in the accent colour.</div>
        <div class="lines">
          <div v-for="line in lines" :key="line.index" class="line key-line">
            <span class="time faint tabular mono">{{ clock(line.start - (props.start ?? 0)) }}</span>
            <span class="key-words">
              <button v-for="(w, i) in line.words" :key="i" type="button" class="key-word"
                :class="'lvl-' + levelOf(line.from + i)" :aria-label="`${w.text}: ${LEVEL_NAMES[levelOf(line.from + i)]}`"
                @click="cycle(line.from + i)">{{ w.text }}</button>
            </span>
          </div>
        </div>
        <div class="row">
          <button class="btn-save" :disabled="busy || !keysChanged" @click="save">
            <BusyLabel :busy="busy" idle="Save key words" busy-text="Saving…" />
          </button>
          <button class="btn btn-ghost btn-sm" :disabled="busy" @click="cancel">Cancel</button>
        </div>
      </div>
      <div v-else key="open" class="lines-wrap">
        <div class="lines">
          <label v-for="line in lines" :key="line.index" class="line">
            <span class="time faint tabular mono">{{ clock(line.start - (props.start ?? 0)) }}</span>
            <input class="input" :value="textOf(line)" type="text" @input="texts[line.index] = $event.target.value" />
          </label>
        </div>
        <div class="row">
          <button class="btn-save" :disabled="busy || saveDisabled" @click="save">
            <BusyLabel :busy="busy" idle="Save changes" busy-text="Saving…" />
          </button>
          <button class="btn btn-ghost btn-sm" :disabled="busy" @click="cancel">Cancel</button>
        </div>
      </div>
    </Transition>
    <Transition name="fade">
      <div v-if="error" class="danger-note error">{{ error }}</div>
    </Transition>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { captionLines, cycleEmphasis, editLine, lineText } from '@renderer/captions/edit'
import { emphasisLevel } from '@renderer/captions/anim'
import { useJobStore } from '../stores/jobStore'
import BusyLabel from './ui/BusyLabel.vue'

const props = defineProps({
  clipId: { type: String, required: true },
  words: { type: Array, required: true },
  edited: { type: Boolean, default: false },
  start: { type: Number, default: null },
  end: { type: Number, default: null },
  // The clip's revision (bumped by Swap/Regenerate) and whether an action
  // is running on it: either one closes the editor, so a replaced clip
  // never receives the old clip's texts.
  revision: { type: Number, default: 0 },
  pending: { type: Boolean, default: false },
})
const emit = defineEmits(['draft'])
const jobStore = useJobStore()

// Mirrors backend.captions.MAX_WORD_CHARS: catch the same limit here so
// a bad edit gets a clear message instead of a 422 after Save.
const MAX_WORD_CHARS = 40

const open = ref(false)
// 'text': edit line texts; 'keys': tap words to change their emphasis.
const mode = ref('text')
const keyWords = ref(null)
const LEVEL_NAMES = ['plain', 'marked', 'key']
const busy = ref(false)
const error = ref('')
// Keyed by line.index (a line's position in the whole, untrimmed clip), not
// by position in `lines`: a trim adds or drops edge lines while the editor
// is open, and positional texts would then land on the wrong lines. A line
// with no entry (it came into view after opening) is left as it is.
const texts = ref({})
// When start/end are set (v2 spec, trimmed clip), only the lines inside the
// clip's bounds are shown/edited — each line keeps its global `from` so
// editLine still applies to the full, untrimmed word list.
const lines = computed(() => {
  const all = captionLines(props.words)
  if (props.start == null || props.end == null) return all
  return all.filter(line => line.end > props.start && line.start < props.end)
})

// Applied last line first, so each line's word index stays valid.
const draft = computed(() => {
  if (!open.value) return null
  if (mode.value === 'keys') return keyWords.value
  let out = props.words
  for (let i = lines.value.length - 1; i >= 0; i--) {
    const line = lines.value[i]
    const text = texts.value[line.index]
    if (text !== undefined && text !== lineText(line)) out = editLine(out, line, text)
  }
  return out
})
watch(draft, d => emit('draft', d))

function textOf(line) {
  return texts.value[line.index] ?? lineText(line)
}

// A replaced clip (new revision) or one an action has started on must not
// keep an editor open over it: the action makes the editor unreachable, and
// the old texts belong to the old words.
watch(() => [props.revision, props.pending], ([revision, pending], [oldRevision]) => {
  if (pending || revision !== oldRevision) close()
})

const clock = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`

// Nothing to save once every line has been cleared out.
const saveDisabled = computed(() => open.value && (draft.value?.length ?? 0) === 0)

function overlongWordLine() {
  for (const line of lines.value) {
    const hasOverlong = textOf(line).split(/\s+/).some(t => t.length > MAX_WORD_CHARS)
    if (hasOverlong) return line
  }
  return null
}

const levelOf = i => emphasisLevel((keyWords.value ?? props.words)[i] || {})
const keysChanged = computed(() => mode.value === 'keys' && keyWords.value !== null &&
  keyWords.value.some((w, i) => emphasisLevel(w) !== emphasisLevel(props.words[i] || {})))
function cycle(i) {
  keyWords.value = cycleEmphasis(keyWords.value ?? props.words, i)
}
function startKeys() {
  keyWords.value = props.words
  error.value = ''
  mode.value = 'keys'
  open.value = true
}

function start() {
  mode.value = 'text'
  texts.value = Object.fromEntries(lines.value.map(line => [line.index, lineText(line)]))
  error.value = ''
  open.value = true
}
function close() {
  open.value = false
  keyWords.value = null
  mode.value = 'text'
  texts.value = {}
}
function cancel() {
  close()
}
async function save() {
  if (mode.value === 'keys') {
    busy.value = true
    error.value = ''
    try {
      await jobStore.saveCaptions(props.clipId, keyWords.value)
      close()
    } catch (e) {
      error.value = e?.response?.data?.detail || 'Failed to save key words'
    } finally {
      busy.value = false
    }
    return
  }
  const overlong = overlongWordLine()
  if (overlong) {
    error.value = `The line at ${clock(overlong.start - (props.start ?? 0))} has a word over ${MAX_WORD_CHARS} characters.`
    return
  }
  busy.value = true
  error.value = ''
  try {
    await jobStore.saveCaptions(props.clipId, draft.value)
    close()
  } catch (e) {
    error.value = e?.response?.data?.detail || 'Failed to save captions'
  } finally {
    busy.value = false
  }
}
async function reset() {
  busy.value = true
  error.value = ''
  try {
    await jobStore.resetCaptions(props.clipId)
  } catch (e) {
    error.value = e?.response?.data?.detail || 'Failed to reset captions'
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.captions-edit { display: flex; flex-direction: column; gap: 8px; }
.captions-header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 3px; }
.field-label { font-size: 12.5px; font-weight: 500; }
.status { font-size: 11px; }
.captions-toggle { display: flex; flex-direction: column; gap: 8px; }
.lines-wrap { display: flex; flex-direction: column; gap: 8px; }
.row { display: flex; gap: 8px; margin-top: 4px; }
.lines { display: flex; flex-direction: column; gap: 6px; max-height: 240px; overflow-y: auto; padding-right: 4px; }
.line { display: flex; align-items: center; gap: 8px; }
.time { width: 40px; flex-shrink: 0; }
.mono { font-family: monospace; }
.line .input { flex: 1; min-width: 0; height: 28px; padding: 0 8px; font-size: 13px; }
.btn-save {
  flex: 1; height: 32px; border: none; border-radius: var(--radius); cursor: pointer;
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  background: var(--accent-soft); color: var(--accent-text); font: 600 12.5px var(--font-sans);
}
.btn-save:disabled { opacity: .6; cursor: default; }
.error { margin-top: 4px; }
.captions-toggle { flex-direction: row; flex-wrap: wrap; }
.keys-hint { font-size: 12px; }
.key-line { align-items: flex-start; }
.key-words { display: flex; flex-wrap: wrap; gap: 4px; }
.key-word {
  border: 1px solid var(--border); background: var(--surface); color: var(--ink); border-radius: 999px;
  padding: 2px 8px; font: 500 12.5px var(--font-sans); cursor: pointer;
}
.lvl { padding: 0 6px; border-radius: 999px; }
.lvl-1 { border-color: var(--accent); color: var(--accent-text); background: var(--accent-soft); }
.lvl-2 { border-color: var(--accent); background: var(--accent); color: var(--on-accent); font-weight: 700; }
</style>
