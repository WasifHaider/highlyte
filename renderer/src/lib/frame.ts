import { SIZES, type Size } from '../constants'
import type { ClipSpec, Layout } from '../schema'
import { cropWindow, type Crop } from './crop'
import { sampleTrack } from './track'
import { zoomCrop } from './zoom'
import type { View } from './view'

// Height of each half of a split frame (9:16 size; other sizes halve
// their own height).
export const PANEL_H = SIZES['9:16'].height / 2

// One video panel: which part of the source it shows (`crop`, source
// pixels), the box it fills (full output width, `boxH` tall, `top` from the
// top edge) and whether it is shown at all.
export type Panel = { crop: Crop; boxH: number; top: number; visible: boolean }

export type FramePlan = { primary: Panel; secondary: Panel | null; fit: boolean }

// Gameplay + facecam: the facecam on top (FACECAM_SHARE of the height), the
// middle of the game below it. The facecam crop is fixed for the whole clip
// (the median of the face track: an overlay doesn't move, and a still crop
// never jitters). The game panel is the primary, so it carries the sound.
export const FACECAM_SHARE = 0.4
// The facecam crop is this many face widths wide (head and shoulders).
export const FACECAM_FACE_WIDTHS = 3.2

const median = (xs: number[]) => {
  const s = [...xs].sort((a, b) => a - b)
  return s.length ? (s.length % 2 ? s[(s.length - 1) / 2] : (s[s.length / 2 - 1] + s[s.length / 2]) / 2) : 0
}

export function facecamCrop(spec: ClipSpec, faceId: number, aspect: number): Crop {
  const { width: srcW, height: srcH } = spec.source
  const face = spec.reframe.faces.find(f => f.id === faceId) ?? spec.reframe.faces[0]
  const pts = face.track
  const cx = median(pts.map(p => p.cx)) * srcW
  const cy = median(pts.map(p => p.cy)) * srcH
  const fw = median(pts.map(p => p.w)) * srcW
  const fh = median(pts.map(p => p.h)) * srcH
  let w = Math.min(Math.max(fw * FACECAM_FACE_WIDTHS, srcW * 0.15), srcW)
  let h = w / aspect
  if (h > srcH) { h = srcH; w = h * aspect }
  // A little below the face centre, so the chin and shoulders are in.
  const x = Math.min(Math.max(cx - w / 2, 0), srcW - w)
  const y = Math.min(Math.max(cy + fh * 0.15 - h / 2, 0), srcH - h)
  return { x, y, w, h }
}

function gameplayPlan(spec: ClipSpec, faceId: number, size: Size): FramePlan {
  const { width: OUT_W, height: OUT_H } = size
  const { width: srcW, height: srcH } = spec.source
  const camH = Math.round(OUT_H * FACECAM_SHARE)
  const gameH = OUT_H - camH
  return {
    primary: { crop: cropWindow(srcW, srcH, 0.5, OUT_W / gameH), boxH: gameH, top: camH, visible: true },
    secondary: { crop: facecamCrop(spec, faceId, OUT_W / camH), boxH: camH, top: 0, visible: true },
    fit: false,
  }
}

// Where each video panel goes at time t. The set of panels depends only on
// the chosen layout, never on the current shot: a panel that disappears at a
// camera cut would be unmounted, and a remounted video in the browser
// preview reloads its source and drifts behind the audio. So the primary
// panel always exists (fit is a letterboxed full-frame crop of it) and the
// secondary exists for the whole clip whenever split is chosen, hidden
// during shots that aren't split.
// `zoom` (lib/zoom.ts) tightens the face crops; fit frames never zoom.
export function framePlan(
  spec: ClipSpec, layout: Layout, view: View, t: number, size: Size = SIZES['9:16'], zoom = 1,
): FramePlan {
  const { width: OUT_W, height: OUT_H } = size
  const PANEL_H = OUT_H / 2
  const { width: srcW, height: srcH } = spec.source
  const faces = spec.reframe.faces
  const facePos = (id: number | undefined) => sampleTrack((faces.find(f => f.id === id) ?? faces[0]).track, t)
  const faceCrop = (id: number | undefined, aspect: number) => {
    const { cx, cy } = facePos(id)
    return zoomCrop(cropWindow(srcW, srcH, cx, aspect), zoom, cy, srcW, srcH)
  }

  if (layout === 'gameplay' && view.kind === 'one') return gameplayPlan(spec, view.faceId, size)

  const hasSecondary = layout === 'split' && faces.length >= 2
  const secondaryId = view.kind === 'two' ? view.bottomId : faces[1]?.id
  const secondary: Panel | null = hasSecondary
    ? {
        crop: faceCrop(secondaryId, OUT_W / PANEL_H),
        boxH: PANEL_H,
        top: PANEL_H,
        visible: view.kind === 'two',
      }
    : null

  if (view.kind === 'fit') {
    const boxH = (OUT_W * srcH) / srcW
    return {
      primary: { crop: { x: 0, y: 0, w: srcW, h: srcH }, boxH, top: (OUT_H - boxH) / 2, visible: true },
      secondary,
      fit: true,
    }
  }

  if (view.kind === 'fill') {
    // A cutaway cropped to fill the frame: the middle of the picture.
    return {
      primary: { crop: cropWindow(srcW, srcH, 0.5, OUT_W / OUT_H), boxH: OUT_H, top: 0, visible: true },
      secondary,
      fit: false,
    }
  }

  const isTwo = view.kind === 'two'
  const boxH = isTwo ? PANEL_H : OUT_H
  return {
    primary: {
      crop: faceCrop(isTwo ? view.topId : view.faceId, OUT_W / boxH),
      boxH,
      top: 0,
      visible: true,
    },
    secondary,
    fit: false,
  }
}
