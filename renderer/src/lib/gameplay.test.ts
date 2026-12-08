import { describe, expect, it } from 'vitest'
import type { ClipSpec } from '../schema'
import { FACECAM_SHARE, facecamCrop, framePlan } from './frame'
import { resolveView } from './view'
import { SIZES } from '../constants'

function spec(faces: ClipSpec['reframe']['faces']): ClipSpec {
  return {
    version: 2, clipId: 'x-0', source: { url: '', width: 1920, height: 1080, fps: 30, duration: 60 },
    start: 20, end: 40, words: [], wordsApprox: false, hookTitle: null, viralityScore: 5,
    reframe: { auto: 'fit', faces, speakerTimeline: [], shots: [], cutsExact: false, posters: 0 },
    silences: [], peaks: [],
  } as ClipSpec
}
// A facecam in the bottom-right corner, wobbling a little.
const cam = { id: 3, track: [0, 10, 20, 30, 40, 50].map((t, i) => ({ t, cx: 0.86 + (i % 2) * 0.01, cy: 0.8, w: 0.06, h: 0.1 })) }
const blip = { id: 4, track: [{ t: 25, cx: 0.3, cy: 0.4, w: 0.05, h: 0.08 }] }

describe('gameplay layout', () => {
  it('follows the longest-seen face and ignores shots', () => {
    expect(resolveView(spec([blip, cam]), 'gameplay', 30)).toEqual({ kind: 'one', faceId: 3 })
    expect(resolveView(spec([]), 'gameplay', 30)).toEqual({ kind: 'fit' })
  })
  it('puts the facecam on top and the middle of the game below', () => {
    const s = spec([cam])
    const size = SIZES['9:16']
    const plan = framePlan(s, 'gameplay', resolveView(s, 'gameplay', 30), 30, size)
    const camH = Math.round(size.height * FACECAM_SHARE)
    expect(plan.secondary).toMatchObject({ top: 0, boxH: camH, visible: true })
    expect(plan.primary).toMatchObject({ top: camH, boxH: size.height - camH })
    const g = plan.primary.crop
    expect(g.x + g.w / 2).toBeCloseTo(960, 0)
    expect(g.w / g.h).toBeCloseTo(size.width / (size.height - camH), 3)
  })
  it('crops the facecam around the median face, inside the frame, the same at every time', () => {
    const s = spec([cam])
    const c = facecamCrop(s, 3, 1080 / 768)
    expect(c.x + c.w).toBeLessThanOrEqual(1920 + 1e-6)
    expect(c.y + c.h).toBeLessThanOrEqual(1080 + 1e-6)
    expect(c.w).toBeCloseTo(Math.max(0.06 * 1920 * 3.2, 1920 * 0.15), 3)
    const a = framePlan(s, 'gameplay', resolveView(s, 'gameplay', 21), 21).secondary
    const b = framePlan(s, 'gameplay', resolveView(s, 'gameplay', 39), 39).secondary
    expect(a).toEqual(b)
  })
})
