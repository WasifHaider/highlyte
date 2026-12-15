import { describe, expect, it } from 'vitest'
import { clampBounds, edgeWarnings, snapToWord, wordsIn } from './trim'
import type { ClipSpec } from '../schema'

const w = (text: string, start: number, end: number) => ({ text, start, end })
const words = [w('so', 1, 1.3), w('this', 1.4, 1.7), w('is', 1.8, 2), w('it.', 2.1, 2.5), w('and', 3, 3.3), w('the', 3.4, 3.6)]

describe('snapToWord', () => {
  it('puts a start handle just before the nearest word, clear of the one before', () => {
    expect(snapToWord(words, 'start', 1.5)).toBe(1.33)   // this: 1.4 - lead, but not before so.end + guard
    expect(snapToWord(words, 'start', 0.2)).toBe(0.78)
  })
  it('puts an end handle just after the nearest word, clear of the next', () => {
    expect(snapToWord(words, 'end', 2.4)).toBe(2.9)      // it.: 2.5 + air
    expect(snapToWord(words, 'end', 3.25)).toBe(3.35)    // and: next word at 3.4 - guard
  })
  it('keeps the raw time when free', () => {
    expect(snapToWord(words, 'end', 2.4444, true)).toBe(2.444)
  })
})

describe('clampBounds', () => {
  const spec = { version: 2, start: 10, end: 30, source: { duration: 100 } } as unknown as ClipSpec
  it('holds a clip to 8-60 s and the spare video', () => {
    expect(clampBounds(spec, 'start', { start: 27, end: 30 })).toEqual({ start: 22, end: 30 })
    expect(clampBounds(spec, 'end', { start: 10, end: 90 })).toEqual({ start: 10, end: 70 })
    expect(clampBounds(spec, 'start', { start: -3, end: 30 })).toEqual({ start: 0, end: 30 })
    expect(clampBounds(spec, 'end', { start: 50, end: 120 })).toEqual({ start: 50, end: 100 })
  })
})

describe('edgeWarnings', () => {
  it('flags a filler opening and a hanging end', () => {
    const t = edgeWarnings(words, { start: 0.9, end: 3.7 }).map(x => x.text)
    expect(t).toEqual(['Opens on filler ("so").', 'Ends on "the": the sentence is left hanging.'])
  })
  it('flags filler phrases and words cut in half', () => {
    const ws = [w('you', 0, 0.2), w('know', 0.3, 0.5), w('what.', 0.6, 1)]
    expect(edgeWarnings(ws, { start: 0, end: 0.8 }).map(x => x.text)).toEqual([
      'Opens on filler ("you know").', 'Ends mid-word ("what.").'])
  })
  it('is quiet on a clean sentence and checks the project length', () => {
    expect(edgeWarnings(words, { start: 1.33, end: 2.9 })).toEqual([])
    expect(edgeWarnings(words, { start: 1.33, end: 2.9 }, { min: 15, max: 60 })[0]).toMatchObject({ edge: 'length', level: 'error' })
  })
  it('lists the words inside by their middles', () => {
    expect(wordsIn(words, { start: 1.2, end: 2.0 }).map(x => x.text)).toEqual(['this', 'is'])
  })
})
