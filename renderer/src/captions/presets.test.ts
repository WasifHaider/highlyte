import { describe, expect, it } from 'vitest'
import { charsShown, emphasisLevel, entranceMotion, fitSize, pickEntrance } from './anim'
import { CAPTION_FONTS, captionWeight } from './captionFonts'
import { cycleEmphasis } from './edit'
import type { Word } from '../schema'
import { CAPTION_GROUPS, CAPTION_PRESETS, presetFor, presetFonts } from './presets'

const visible = CAPTION_PRESETS.filter(p => !p.hidden)

describe('caption presets table', () => {
  it('has the 31 named styles in LOUD / ON A BOX / CALM', () => {
    expect(visible).toHaveLength(31)
    const count = (g: string) => visible.filter(p => p.group === g).length
    expect([count('loud'), count('box'), count('calm')]).toEqual([8, 11, 12])
    expect(CAPTION_GROUPS.map(g => g.label)).toEqual(['LOUD', 'ON A BOX', 'CALM'])
    expect(visible.filter(p => p.group === 'loud').map(p => p.label)).toEqual(
      ['Bold pop', 'Karaoke', 'Typewriter', 'One word', 'Neon', '3D pop', 'Gradient', 'Beast'])
    expect(visible.filter(p => p.group === 'box').map(p => p.label)).toEqual(
      ['Boxed', 'Subtitle', 'Highlight', 'Comic', 'Terminal', 'Soft glass', 'Magazine', 'Highlighter', 'Paper', 'Label', 'Sticker'])
    expect(visible.filter(p => p.group === 'calm').map(p => p.label)).toEqual(
      ['Clean', 'Minimal', 'Handwritten', 'Serif', 'Quiet', 'Editorial', 'Notebook', 'Script mix', 'Cinema', 'Lyric', 'Duo', 'Retro'])
  })
  it('has unique ids and keeps the three old ids', () => {
    const ids = CAPTION_PRESETS.map(p => p.id)
    expect(new Set(ids).size).toBe(ids.length)
    for (const id of ['karaoke', 'pop', 'clean']) expect(presetFor(id).legacy).toBe(id)
    expect(presetFor('nope').id).toBe('karaoke')
  })
  it('only uses fonts the lazy loader knows, with real family names', async () => {
    for (const p of CAPTION_PRESETS) {
      for (const f of presetFonts(p)) {
        const entry = CAPTION_FONTS[f.id as keyof typeof CAPTION_FONTS]
        expect(entry, `${p.id} ${f.id}`).toBeTruthy()
        const m = await entry.load() as unknown as { getInfo: () => { fontFamily: string; fonts: Record<string, Record<string, unknown>> } }
        const info = m.getInfo()
        expect(info.fontFamily).toBe(entry.family)
        expect(Object.keys(info.fonts.normal)).toContain(String(captionWeight(f.id, f.weight)))
        if (f.italic) expect(entry.italic).toBe(true)
      }
    }
  })
})

describe('caption animation helpers', () => {
  it('reads old boolean emphasis as a level', () => {
    expect(emphasisLevel({ emphasis: true })).toBe(1)
    expect(emphasisLevel({ emphasis: false })).toBe(0)
    expect(emphasisLevel({})).toBe(0)
    expect(emphasisLevel({ emphasis: 2 })).toBe(2)
  })
  it('picks entrances deterministically and varies them', () => {
    const p = presetFor('bold-pop')
    expect(pickEntrance(p, 'w-1.2-0')).toBe(pickEntrance(p, 'w-1.2-0'))
    const kinds = new Set(Array.from({ length: 40 }, (_, i) => pickEntrance(p, `w-${i}`)))
    expect(kinds.size).toBeGreaterThan(4)
    expect(pickEntrance(presetFor('neon'), 'x')).toBe('flicker')
  })
  it('never repeats the previous entrance', () => {
    const p = presetFor('bold-pop')
    for (let i = 0; i < 50; i++) {
      const a = pickEntrance(p, `a${i}`)
      expect(pickEntrance(p, `a${i}`, a)).not.toBe(a)
    }
  })
  it('ends every entrance at rest', () => {
    for (const k of ['fade', 'soft', 'pop', 'bounce', 'slide-up', 'slide-left', 'slide-right', 'drop', 'zoom', 'blur', 'rotate', 'flicker', 'wipe'] as const) {
      const m = entranceMotion(k, 1, 1)
      expect(m.opacity, k).toBe(1)
      expect(m.transform.replace(/translate[XY]\(0px\)|scale\(1\)|rotate\(0deg\)|\s/g, ''), k).toBe('')
    }
  })
  it('shrinks long words to fit and types characters over the word', () => {
    expect(fitSize('NAHI', 132, 800, 0.5)).toBe(132)
    expect(fitSize('ZINDAGIYAAN', 160, 800, 0.78)).toBeLessThan(100)
    const w = { text: 'hello', start: 1, end: 1.5 }
    expect(charsShown(w, 0.9)).toBe(0)
    expect(charsShown(w, 1)).toBe(1)
    expect(charsShown(w, 2)).toBe(5)
  })
  it('cycles emphasis none -> marked -> key -> none', () => {
    let ws: Word[] = [{ text: 'a', start: 0, end: 1 }, { text: 'b', start: 1, end: 2, emphasis: true }]
    ws = cycleEmphasis(ws, 0)
    expect(ws[0].emphasis).toBe(1)
    ws = cycleEmphasis(cycleEmphasis(ws, 0), 1)
    expect(ws.map(w => w.emphasis)).toEqual([2, 2])
    expect(cycleEmphasis(ws, 0)[0].emphasis).toBe(0)
  })
})
