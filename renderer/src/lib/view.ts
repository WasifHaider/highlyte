import type { ClipSpec, ClipStyle, Cutaway, Layout, Shot } from '../schema'
import { activeShotIndex } from './shots'
import { activeFace } from './speaker'

// What the frame shows at time t. Clips with shots switch at each camera
// cut; clips analysed before shots existed keep the old whole-clip rules.
// `fill` is a cutaway shown cropped to fill the frame (style.cutaway).
export type View =
  | { kind: 'fit' }
  | { kind: 'fill' }
  | { kind: 'one'; faceId: number }
  | { kind: 'two'; topId: number; bottomId: number }

// A no-face shot shorter than this, between two face shots, is a detector
// blink or a flash, not a cutaway: the frame keeps the previous framing.
// Older specs place shot edges between two 5 fps samples and merge less,
// so they get a longer hold.
export const BLINK_HOLD_S = 0.4
export const BLINK_HOLD_OLD_S = 1.0

const isFace = (s: Shot | undefined) => !!s && s.kind !== 'none' && s.faceIds.length > 0

function isBlink(shots: Shot[], i: number, exact: boolean): boolean {
  const s = shots[i]
  if (isFace(s) || i === 0 || !isFace(shots[i - 1]) || !isFace(shots[i + 1])) return false
  return s.end - s.start < (exact ? BLINK_HOLD_S : BLINK_HOLD_OLD_S)
}

// The face seen longest in the clip's file (a facecam is in every frame).
export function mainFace(spec: ClipSpec): number {
  const faces = spec.reframe.faces
  return faces.reduce((best, f) => (f.track.length > best.track.length ? f : best), faces[0]).id
}

export function resolveView(spec: ClipSpec, layout: Layout, t: number, cutaway: Cutaway = 'fit', fps?: number): View {
  const { faces, speakerTimeline } = spec.reframe
  // Gameplay + facecam: the facecam sits still in a corner over the game,
  // so the frame never follows shots or speakers (lib/frame.ts places it).
  if (layout === 'gameplay') return faces.length ? { kind: 'one', faceId: mainFace(spec) } : { kind: 'fit' }
  const shots = spec.reframe.shots ?? []
  if (faces.length === 0 || layout === 'fit') return { kind: 'fit' }

  const away: View = cutaway === 'fill' ? { kind: 'fill' } : { kind: 'fit' }
  let i = activeShotIndex(shots, t, fps)
  if (i >= 0 && !isFace(shots[i])) {
    // Hold the previous face shot's framing through a blink, or through
    // every cutaway when the clip asks for that.
    if (!(cutaway === 'hold' || isBlink(shots, i, spec.reframe.cutsExact ?? false))) return away
    let j = i
    while (j > 0 && !isFace(shots[j])) j--
    if (!isFace(shots[j])) return away // the clip opens on a cutaway: nothing to hold
    i = j
  }
  const shot = i >= 0 ? shots[i] : null
  if (shot) {
    if (!isFace(shot)) return away
    if (layout === 'split' && shot.kind === 'two') return { kind: 'two', topId: shot.faceIds[0], bottomId: shot.faceIds[1] }
    if (layout === 'speaker') {
      const speaking = activeFace(speakerTimeline, t)
      if (speaking !== null && shot.faceIds.includes(speaking)) return { kind: 'one', faceId: speaking }
    }
    return { kind: 'one', faceId: shot.faceIds[0] }
  }

  if (layout === 'split' && faces.length >= 2) {
    const [top, bottom] = [faces[0], faces[1]].sort((a, b) => (a.track[0]?.cx ?? 0.5) - (b.track[0]?.cx ?? 0.5))
    return { kind: 'two', topId: top.id, bottomId: bottom.id }
  }
  if (layout === 'speaker') return { kind: 'one', faceId: activeFace(speakerTimeline, t) ?? faces[0].id }
  return { kind: 'one', faceId: faces[0].id }
}

// Split layout puts captions on the seam between the two panels, but only
// while the frame is actually split — a close-up within a split clip keeps
// captions off the speaker's face.
export function captionPositionAt(spec: ClipSpec, style: ClipStyle, t: number, fps?: number): 'lower' | 'middle' {
  if (resolveView(spec, style.layout, t, style.cutaway ?? 'fit', fps).kind === 'two') return 'middle'
  if (style.layout === 'split') return 'lower'
  return style.captionPosition
}
