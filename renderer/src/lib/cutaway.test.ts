import { describe, expect, it } from 'vitest'
import fixture from '../__fixtures__/clip-spec.json'
import { stripStyle } from '../layouts/LayoutView'
import { clipSpecSchema, clipStyleSchema, type Shot } from '../schema'
import { framePlan } from './frame'
import { activeShot, activeShotIndex, onFrameGrid } from './shots'
import { BLINK_HOLD_OLD_S, resolveView } from './view'

const FPS = 30
const withShots = (shots: Shot[], cutsExact = true) =>
  clipSpecSchema.parse({ ...fixture, reframe: { ...fixture.reframe, shots, cutsExact } })

// Face shot, B-roll, face shot, as the backend writes them (clip time).
const broll = withShots([
  { start: 0, end: 2, kind: 'one', faceIds: [0] },
  { start: 2, end: 3.5, kind: 'none', faceIds: [] },
  { start: 3.5, end: 8, kind: 'one', faceIds: [1] },
])

describe('cutaways', () => {
  it('default: a cutaway is fit (blurred background), switching on the cut frame', () => {
    expect(resolveView(broll, 'follow', 2 - 1 / FPS, 'fit', FPS)).toEqual({ kind: 'one', faceId: 0 })
    expect(resolveView(broll, 'follow', 2, 'fit', FPS)).toEqual({ kind: 'fit' })
    expect(resolveView(broll, 'follow', 3.5 - 1 / FPS, 'fit', FPS)).toEqual({ kind: 'fit' })
    expect(resolveView(broll, 'follow', 3.5, 'fit', FPS)).toEqual({ kind: 'one', faceId: 1 })
  })
  it('fill crops the cutaway to the frame instead', () => {
    const view = resolveView(broll, 'follow', 2.5, 'fill', FPS)
    expect(view).toEqual({ kind: 'fill' })
    const plan = framePlan(broll, 'follow', view, 2.5)
    expect(plan.fit).toBe(false)
    expect(plan.primary.crop.x).toBeCloseTo((1920 - plan.primary.crop.w) / 2)
  })
  it('hold keeps the previous framing through the cutaway', () => {
    expect(resolveView(broll, 'follow', 2.5, 'hold', FPS)).toEqual({ kind: 'one', faceId: 0 })
  })
  it('a clip that opens on a cutaway has nothing to hold', () => {
    const opens = withShots([{ start: 0, end: 2, kind: 'none', faceIds: [] }, { start: 2, end: 8, kind: 'one', faceIds: [0] }])
    expect(resolveView(opens, 'follow', 1, 'hold', FPS)).toEqual({ kind: 'fit' })
  })
  it('the fit layout ignores the cutaway setting', () => {
    expect(resolveView(broll, 'fit', 1, 'fill', FPS)).toEqual({ kind: 'fit' })
  })
})

describe('blinks (short no-face shots between face shots) hold the framing', () => {
  const blink = (len: number, exact: boolean) => withShots([
    { start: 0, end: 2, kind: 'one', faceIds: [0] },
    { start: 2, end: 2 + len, kind: 'none', faceIds: [] },
    { start: 2 + len, end: 8, kind: 'one', faceIds: [0] },
  ], exact)
  it('under 0.4 s on frame-accurate specs', () => {
    expect(resolveView(blink(0.3, true), 'follow', 2.1, 'fit', FPS)).toEqual({ kind: 'one', faceId: 0 })
    expect(resolveView(blink(0.6, true), 'follow', 2.1, 'fit', FPS)).toEqual({ kind: 'fit' })
  })
  it('under 1 s on older specs, whose shot edges are less certain', () => {
    expect(resolveView(blink(0.8, false), 'follow', 2.1, 'fit', FPS)).toEqual({ kind: 'one', faceId: 0 })
    expect(resolveView(blink(BLINK_HOLD_OLD_S + 0.2, false), 'follow', 2.1, 'fit', FPS)).toEqual({ kind: 'fit' })
  })
  it('raw old specs without cutsExact are treated as old', () => {
    const raw = structuredClone(blink(0.8, false)) as { reframe: { cutsExact?: boolean } }
    delete raw.reframe.cutsExact
    expect(resolveView(raw as never, 'follow', 2.1)).toEqual({ kind: 'one', faceId: 0 })
  })
})

describe('frame grid', () => {
  it('a frame drawn on a cut counts as the new shot despite 1 ms rounding', () => {
    const shots = [{ start: 0, end: 2.001, kind: 'one' as const, faceIds: [0] },
      { start: 2.001, end: 4, kind: 'none' as const, faceIds: [] }]
    expect(activeShotIndex(shots, 2, FPS)).toBe(1)
    expect(activeShotIndex(shots, 2 - 1 / FPS, FPS)).toBe(0)
    expect(activeShot(shots, 2)?.kind).toBe('one')            // without fps: exact comparison, as before
  })
  it('maps clip time to the source frame on screen', () => {
    // A clip starting 1.01 s into the file shows source frame round(1.01 * 30) = 30 first.
    expect(onFrameGrid(0, 1.01, FPS, 30)).toBeCloseTo(1 - 1.01)
    expect(onFrameGrid(1 / FPS, 1.01, FPS, 30)).toBeCloseTo(31 / 30 - 1.01)
    expect(onFrameGrid(0.5, 0, 0)).toBe(0.5)
  })
  it('a 25 fps source switches on the output frame that first shows the new shot', () => {
    // Cut at source frame 51 (2.04 s). Output frames at 30 fps: 61 (2.0333 s)
    // still shows source frame 50, 62 (2.0667 s) shows 51.
    const shots = [{ start: 0, end: 2.04, kind: 'one' as const, faceIds: [0] },
      { start: 2.04, end: 4, kind: 'none' as const, faceIds: [] }]
    expect(activeShotIndex(shots, onFrameGrid(61 / 30, 0, 30, 25), 30)).toBe(0)
    expect(activeShotIndex(shots, onFrameGrid(62 / 30, 0, 30, 25), 30)).toBe(1)
  })
})

describe('preview shot strip', () => {
  it('shows the shot\'s own still', () => {
    expect(stripStyle('s.jpg', 0, 3).backgroundPosition).toBe('0% 0')
    expect(stripStyle('s.jpg', 2, 3).backgroundPosition).toBe('100% 0')
    expect(stripStyle('s.jpg', 1, 3).backgroundSize).toBe('300% 100%')
    expect(stripStyle('s.jpg', 0, 1).backgroundPosition).toBe('0 0')
  })
  it('style parses the cutaway setting with a blur-fit default', () => {
    const base = { layout: 'follow', captionPreset: 'clean', showHook: false, hookTitle: null, accent: '#ffffff', captionPosition: 'lower' }
    expect(clipStyleSchema.parse(base).cutaway).toBe('fit')
    expect(clipStyleSchema.parse({ ...base, cutaway: 'hold' }).cutaway).toBe('hold')
  })
})
