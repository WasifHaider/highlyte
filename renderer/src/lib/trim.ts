import type { ClipSpec } from '../schema'
import { fileDuration } from './timeline'

export const MIN_CLIP_S = 8
export const MAX_CLIP_S = 60
export const NUDGE_S = 0.5
export const LEAD_S = 0.22
export const AIR_S = 0.4
export const PREV_GUARD_S = 0.03
export const NEXT_GUARD_S = 0.05

export type Bounds = { start: number; end: number }
export type Move = { ok: true; bounds: Bounds } | { ok: false; reason: string }

const EDGE = 'That is the edge of the spare video.'
const ENDS = /[.?!]["')\]]?$/
const r3 = (n: number) => Math.round(n * 1000) / 1000

export const canTrim = (spec: ClipSpec) => fileDuration(spec) !== null

// The hard length limits: MIN/MAX_CLIP_S, or a project's own (a ranking
// video's short moments allow hardMin 3 s, hardMax 30 s; backend main.py).
export type Hard = { hardMin?: number; hardMax?: number } | null | undefined
const hardMin = (h?: Hard) => h?.hardMin ?? MIN_CLIP_S
const hardMax = (h?: Hard) => h?.hardMax ?? MAX_CLIP_S

function check(spec: ClipSpec, b: Bounds, hard?: Hard): Move {
  const file = fileDuration(spec) as number
  if (b.start < 0 || b.end > file + 1e-6) return { ok: false, reason: EDGE }
  if (b.end - b.start < hardMin(hard) - 1e-6) return { ok: false, reason: `Clips must be at least ${hardMin(hard)} s.` }
  if (b.end - b.start > hardMax(hard) + 1e-6) return { ok: false, reason: `Clips can be at most ${hardMax(hard)} s.` }
  return { ok: true, bounds: { start: r3(b.start), end: r3(b.end) } }
}

export function nudge(spec: ClipSpec, edge: 'start' | 'end', deltaS: number, hard?: Hard): Move {
  if (!canTrim(spec)) return { ok: false, reason: 'Re-run the video to trim this clip.' }
  const file = fileDuration(spec) as number
  const b = { start: spec.start, end: spec.end }
  if (edge === 'start') b.start = Math.min(Math.max(0, r3(b.start + deltaS)), b.end)
  else b.end = Math.max(Math.min(file, r3(b.end + deltaS)), b.start)
  if (b.start === spec.start && b.end === spec.end) return { ok: false, reason: EDGE }
  return check(spec, b, hard)
}

export function sentence(spec: ClipSpec, edge: 'start' | 'end', dir: -1 | 1, hard?: Hard): Move {
  if (!canTrim(spec)) return { ok: false, reason: 'Re-run the video to trim this clip.' }
  const words = spec.words
  const file = fileDuration(spec) as number
  const none = dir < 0 ? 'No earlier sentence in the spare video.' : 'No later sentence in the spare video.'
  if (edge === 'start') {
    const starts = words.map((w, i) => i).filter(i => i === 0 || ENDS.test(words[i - 1].text))
    const current = words.findIndex(w => w.start >= spec.start - 1e-6)
    const pickI = dir < 0 ? [...starts].reverse().find(i => i < current) : starts.find(i => i > current)
    if (pickI === undefined || current < 0) return { ok: false, reason: none }
    const w = words[pickI]
    let t = w.start - LEAD_S
    if (pickI > 0) t = Math.max(t, words[pickI - 1].end + PREV_GUARD_S)
    return check(spec, { start: Math.min(Math.max(t, 0), w.start), end: spec.end }, hard)
  }
  const ends = words.map((w, i) => i).filter(i => ENDS.test(words[i].text))
  let current = -1
  words.forEach((w, i) => { if (w.end <= spec.end + 1e-6) current = i })
  const pickI = dir > 0 ? ends.find(i => i > current) : [...ends].reverse().find(i => i < current)
  if (pickI === undefined) return { ok: false, reason: none }
  const w = words[pickI]
  let t = w.end + AIR_S
  if (pickI < words.length - 1) t = Math.min(t, words[pickI + 1].start - NEXT_GUARD_S)
  return check(spec, { start: spec.start, end: Math.max(Math.min(t, file), w.end) }, hard)
}

// ---- Trim editor (phase 4) ----

// Mirrors backend/pipeline/lang.py: words a clip shouldn't open on, and
// words that leave its last line hanging. Keep the two in step.
export const FILLER_START = new Set([
  'uh', 'um', 'umm', 'uhh', 'hmm', 'erm', 'so', 'like', 'basically', 'okay', 'ok', 'yeah', 'right', 'well',
  'anyway', 'anyways', 'alright',
  'toh', 'matlab', 'acha', 'achha', 'accha', 'haan', 'han', 'arey', 'arre', 'yaar', 'bas', 'dekho', 'dekh',
  'suno', 'chalo', 'haina', 'bhai',
])
export const FILLER_PHRASES = [
  ['you', 'know'], ['i', 'mean'], ['okay', 'so'], ['ok', 'so'], ['so', 'yeah'], ['yeah', 'so'], ['kind', 'of'],
  ['sort', 'of'], ['and', 'so'], ['but', 'yeah'], ['toh', 'basically'], ['matlab', 'ki'], ['dekho', 'na'],
  ['haan', 'toh'], ['acha', 'toh'], ['toh', 'matlab'], ['toh', 'haan'],
]
export const HANGING_END = new Set([
  'but', 'because', 'and', 'so', 'or', 'the', 'a', 'an', 'of',
  'lekin', 'kyunki', 'aur', 'toh', 'magar', 'agar', 'jab', 'ya', 'ki',
])

export type Limits = { min: number; max: number; low?: number; high?: number; hardMin?: number; hardMax?: number }
export type Warning = { edge: 'start' | 'end' | 'length'; level: 'warn' | 'error'; text: string }

type W = { text: string; start: number; end: number }
const bare = (t: string) => t.toLowerCase().replace(/[^\p{L}\p{N}']/gu, '')

/** The clip's words (file time), the ones whose middle is inside it. */
export const wordsIn = (words: W[], b: Bounds) => words.filter(w => (w.start + w.end) / 2 >= b.start && (w.start + w.end) / 2 <= b.end)

/** Where a dragged handle lands: just before the nearest word start (start
 * handle) or just after the nearest word end (end handle), never into the
 * neighbouring word. `free` (Alt held) keeps the raw time. */
export function snapToWord(words: W[], edge: 'start' | 'end', t: number, free = false): number {
  if (free || words.length === 0) return r3(t)
  if (edge === 'start') {
    let best = 0
    words.forEach((w, i) => { if (Math.abs(w.start - t) < Math.abs(words[best].start - t)) best = i })
    let s = words[best].start - LEAD_S
    if (best > 0) s = Math.max(s, words[best - 1].end + PREV_GUARD_S)
    return r3(Math.max(0, Math.min(s, words[best].start)))
  }
  let best = 0
  words.forEach((w, i) => { if (Math.abs(w.end - t) < Math.abs(words[best].end - t)) best = i })
  let e = words[best].end + AIR_S
  if (best < words.length - 1) e = Math.min(e, words[best + 1].start - NEXT_GUARD_S)
  return r3(Math.max(e, words[best].end))
}

/** Hard limits a drag is held to: the spare video, and MIN/MAX_CLIP_S (or
 * the project's own, see Hard). */
export function clampBounds(spec: ClipSpec, edge: 'start' | 'end', b: Bounds, hard?: Hard): Bounds {
  const file = fileDuration(spec) ?? spec.end
  const lo = hardMin(hard)
  const hi = hardMax(hard)
  let { start, end } = b
  if (edge === 'start') start = Math.min(Math.max(0, start, end - hi), end - lo)
  else end = Math.max(Math.min(file, end, start + hi), start + lo)
  return { start: r3(Math.max(0, start)), end: r3(Math.min(file, end)) }
}

/** What the trim editor flags: a filler opening, a cut-off word, a hanging
 * last line, and a length outside the job's campaign/preset range. */
export function edgeWarnings(words: W[], b: Bounds, limits?: Limits | null): Warning[] {
  const out: Warning[] = []
  const inside = wordsIn(words, b)
  const len = b.end - b.start
  if (inside.length) {
    const first = bare(inside[0].text)
    const second = inside[1] ? bare(inside[1].text) : ''
    if (FILLER_PHRASES.some(([a, c]) => a === first && c === second)) {
      out.push({ edge: 'start', level: 'warn', text: `Opens on filler ("${inside[0].text} ${inside[1].text}").` })
    } else if (FILLER_START.has(first)) {
      out.push({ edge: 'start', level: 'warn', text: `Opens on filler ("${inside[0].text}").` })
    }
    const last = inside[inside.length - 1]
    if (HANGING_END.has(bare(last.text)) && !ENDS.test(last.text)) {
      out.push({ edge: 'end', level: 'warn', text: `Ends on "${last.text}": the sentence is left hanging.` })
    }
  }
  const cutStart = words.find(w => w.start < b.start - 0.02 && w.end > b.start + 0.06)
  if (cutStart) out.push({ edge: 'start', level: 'warn', text: `Starts mid-word ("${cutStart.text}").` })
  const cutEnd = words.find(w => w.start < b.end - 0.06 && w.end > b.end + 0.02)
  if (cutEnd) out.push({ edge: 'end', level: 'warn', text: `Ends mid-word ("${cutEnd.text}").` })
  if (limits) {
    if (len < limits.min - 1e-6) out.push({ edge: 'length', level: 'error', text: `Shorter than ${limits.min} s, the minimum for this project.` })
    else if (len > limits.max + 1e-6) out.push({ edge: 'length', level: 'error', text: `Longer than ${limits.max} s, the maximum for this project.` })
  }
  return out
}
