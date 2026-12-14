import { describe, expect, it } from 'vitest'
import fixture from '../__fixtures__/clip-spec.json'
import { clipSpecSchema, rankingPropsSchema } from '../schema'
import { CARD_OVERLAP_S, CARD_S, INTRO_S, OUTRO_S, rankingSeconds, rankingTimeline, topNumber } from './ranking'

const spec = clipSpecSchema.parse(fixture)
const entry = (rank: number, start: number, end: number) => ({
  rank, label: 'Moment ' + rank, spec: { ...spec, start, end }, style: { tighten: 'off' },
})

describe('rankingTimeline', () => {
  it('lays out intro, a card before each entry, then the outro', () => {
    const t = rankingTimeline([entry(2, 1, 5), entry(1, 1, 7)], 30, { showIntro: true, showOutro: true })
    expect(t.introFrames).toBe(Math.round(INTRO_S * 30))
    const [a, b] = t.entries
    expect(a.cardFrom).toBe(t.introFrames)
    expect(a.clipFrom).toBe(a.cardFrom + Math.round(CARD_S * 30) - Math.round(CARD_OVERLAP_S * 30))
    expect(a.clipFrames).toBe(120)
    expect(b.cardFrom).toBe(a.clipFrom + a.clipFrames)
    expect(t.outroFrom).toBe(b.clipFrom + b.clipFrames)
    expect(t.outroFrames).toBe(Math.round(OUTRO_S * 30))
    expect(t.total).toBe(t.outroFrom + t.outroFrames)
  })

  it('drops the intro and outro when they are off', () => {
    const t = rankingTimeline([entry(1, 1, 5)], 30, { showIntro: false, showOutro: false })
    expect(t.introFrames).toBe(0)
    expect(t.entries[0].cardFrom).toBe(0)
    expect(t.total).toBe(t.entries[0].clipFrom + 120)
  })

  it('matches the seconds the backend sizes renders with', () => {
    const t = rankingTimeline([entry(3, 1, 5), entry(2, 1, 9), entry(1, 1, 7)], 30, { showIntro: true })
    expect(t.total / 30).toBeCloseTo(rankingSeconds([4, 8, 6], true, false), 1)
    // backend ranking.total_seconds([4, 8, 6]) = 2.2 + 3 * 0.8 + 18
    expect(rankingSeconds([4, 8, 6])).toBe(22.6)
    expect(rankingSeconds([4], false, true)).toBe(6.8)
  })
})

describe('topNumber', () => {
  it('reads the N from a "Top N" title', () => {
    expect(topNumber('Top 5 MrBeast Oops Moments')).toBe(5)
    expect(topNumber('my TOP10 fails')).toBe(10)
    expect(topNumber('Best fails')).toBeNull()
  })
})

describe('rankingPropsSchema', () => {
  const props = {
    title: 'Top 1', aspect: '16:9', showIntro: true, showOutro: false, outroText: '', showLabels: true,
    entries: [{ rank: 1, label: 'x', spec, style: {
      layout: 'fit', captionPreset: 'karaoke', showHook: false, hookTitle: '', accent: '#FFD400',
      captionPosition: 'lower', aspect: '16:9',
    } }],
  }
  it('accepts a wide ranking and fills the accent', () => {
    const p = rankingPropsSchema.parse(props)
    expect(p.accent).toBe('#FFD400')
    expect(p.entries[0].style.aspect).toBe('16:9')
  })
  it('refuses an empty or oversized countdown', () => {
    expect(() => rankingPropsSchema.parse({ ...props, entries: [] })).toThrow()
    expect(() => rankingPropsSchema.parse({ ...props, entries: Array(11).fill(props.entries[0]) })).toThrow()
  })
})
