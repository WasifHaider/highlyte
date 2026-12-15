import { CAPTION_GROUPS, CAPTION_PRESETS } from '@renderer/captions/presets'

export const LAYOUTS = [
  { value: 'follow', label: 'Follow face', minFaces: 1 },
  { value: 'speaker', label: 'Follow speaker', minFaces: 1 },
  { value: 'split', label: 'Split screen', minFaces: 2 },
  { value: 'fit', label: 'Fit with blur', minFaces: 0 },
  // Streams: the facecam on top, the game below (renderer lib/frame.ts).
  { value: 'gameplay', label: 'Gameplay + facecam', minFaces: 1 },
]

export const ACCENT_PRESETS = ['#FFD400', '#FFFFFF', '#00E0B8', '#4DA3FF', '#FF5C8A', '#FF8A00', '#B388FF', '#14201F']

// Ids match FontId in backend/spec.py and renderer/src/fonts.ts.
export const FONTS = [
  { value: 'montserrat', label: 'Montserrat' },
  { value: 'poppins', label: 'Poppins' },
  { value: 'anton', label: 'Anton' },
  { value: 'bebas', label: 'Bebas Neue' },
]

export const PROGRESS_BARS = [
  { value: 'off', label: 'Off' },
  { value: 'top', label: 'Top edge' },
  { value: 'bottom', label: 'Bottom edge' },
]

export const ASPECTS = [
  { value: '9:16', label: '9:16 vertical' },
  { value: '4:5', label: '4:5 portrait' },
  { value: '1:1', label: '1:1 square' },
]

export const ZOOMS = [
  { value: 'off', label: 'Off' },
  { value: 'emphasis', label: 'Punch-in on key words' },
  { value: 'dynamic', label: 'Dynamic' },
]

export const TIGHTEN = [
  { value: 'off', label: 'Off' },
  { value: 'pauses', label: 'Cut long pauses' },
  { value: 'all', label: 'Cut pauses and um/uh' },
]

// What the frame shows when the video cuts away from the speaker (B-roll,
// a screen, any shot with no face): blur-fit is the default.
export const CUTAWAYS = [
  { value: 'fit', label: 'Whole picture, blurred behind' },
  { value: 'fill', label: 'Fill the frame (crop the middle)' },
  { value: 'hold', label: 'Keep the speaker framing' },
]

export const DEFAULT_BRAND_KIT = { accent: '#FFD400', font: 'montserrat', progressBar: 'off' }

// Caption styles come from the renderer's table (31 in three groups), so
// the picker, the preview and the export share one list.
export const PRESETS = CAPTION_PRESETS.filter(p => !p.hidden).map(p => ({
  value: p.id, label: `${CAPTION_GROUPS.find(g => g.id === p.group).label} · ${p.label}`,
}))

export const DEFAULT_CAPTION_PRESET = 'bold-pop'

// Font for captions: the style's own, or a brand font over it.
export const CAPTION_FONTS = [
  { value: 'preset', label: "Style's own font" },
  { value: 'montserrat', label: 'Montserrat' },
  { value: 'poppins', label: 'Poppins' },
  { value: 'anton', label: 'Anton' },
  { value: 'bebas', label: 'Bebas Neue' },
]

// With per-shot tracks a clip can have >= 2 faces overall (e.g. two
// close-ups) without ever showing two people at once, so split needs its
// own rule: only offer it when some shot actually splits the frame.
// Clips analysed before shots existed have no `shots` array and keep the
// old face-count rule.
export function layoutAllowed(layout, reframe) {
  const entry = LAYOUTS.find(l => l.value === layout)
  if (!entry) return false
  if (layout === 'split' && reframe?.shots?.length) {
    return reframe.shots.some(s => s.kind === 'two')
  }
  return (reframe?.faces?.length || 0) >= entry.minFaces
}
