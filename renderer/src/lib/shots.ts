import type { Shot } from '../schema'

// Shot times are rounded (to 1 ms in clip time); a frame drawn exactly on
// a cut must still count as the new shot, so with a frame-grid time (see
// onFrameGrid) a shot starts this much early. Far under one frame (8 ms at
// 120 fps), so the frame before a cut never does.
export const CUT_TOLERANCE_S = 0.002

export function activeShotIndex(shots: Shot[] | undefined, t: number, fps?: number): number {
  if (!shots || shots.length === 0) return -1
  const eps = fps ? CUT_TOLERANCE_S : 0
  let current = -1
  for (let i = 0; i < shots.length; i++) {
    if (shots[i].start <= t + eps) current = i
    else break
  }
  return current === -1 ? 0 : current
}

export function activeShot(shots: Shot[] | undefined, t: number, fps?: number): Shot | null {
  const i = activeShotIndex(shots, t, fps)
  return i === -1 || !shots ? null : shots[i]
}

// The start time of the source frame actually on screen at clip time t, so
// the framing switches on the same frame as the picture at a cut, not a
// frame early or late. The composition (at `fps`) plays the file from
// round(start * fps); each output frame shows the source frame (at
// `srcFps`) that is up at that moment. Cut times from the backend are
// source-frame starts (k / srcFps). `start` is the clip's offset in the file.
export function onFrameGrid(t: number, start: number, fps: number, srcFps?: number): number {
  if (!fps) return t
  let file = Math.round((start + t) * fps) / fps
  if (srcFps && srcFps > 0) file = Math.floor(file * srcFps + 1e-4) / srcFps
  return file - start
}
