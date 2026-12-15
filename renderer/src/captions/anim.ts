import { random } from 'remotion'
import type { Word } from '../schema'
import type { CaptionPresetDef, Entrance } from './presets'

// Emphasis is a level: 0 none, 1 marked (the hook-title call's key words),
// 2 key (the strongest one or two words of a page, picked in code). Specs
// from before levels store true/false; true reads as 1.
export const emphasisLevel = (w: Pick<Word, 'emphasis'>): 0 | 1 | 2 => {
  const e = w.emphasis as unknown
  if (e === true) return 1
  if (e === 2) return 2
  if (e === 1) return 1
  return 0
}

// The entrance a word (or page) gets: the preset's only one, or one picked
// from its list by a seed, so the preview and the export always agree and
// neighbouring words rarely repeat.
export function pickEntrance(p: CaptionPresetDef, seed: string, prev?: Entrance): Entrance {
  const list = p.entrance
  if (list.length <= 1) return list[0] ?? 'none'
  let i = Math.floor(random(seed) * list.length)
  if (list[i] === prev) i = (i + 1) % list.length
  return list[i]
}

export type Motion = { opacity: number; transform: string; filter?: string; clipPath?: string }

// How an element looks `p` of the way into its entrance (a spring may
// overshoot past 1). `lin` is the plain 0..1 time progress, for effects that
// must not overshoot (opacity, wipes).
export function entranceMotion(kind: Entrance, p: number, lin: number): Motion {
  const o = Math.min(1, Math.max(0, lin * 2.5))
  switch (kind) {
    case 'none':
      return { opacity: 1, transform: '' }
    case 'fade':
      return { opacity: lin, transform: '' }
    case 'soft':
      return { opacity: lin, transform: `scale(${0.92 + 0.08 * p})` }
    case 'pop':
      return { opacity: o, transform: `scale(${0.35 + 0.65 * p})` }
    case 'bounce':
      return { opacity: o, transform: `translateY(${(1 - p) * 70}px) scale(${0.6 + 0.4 * p})` }
    case 'slide-up':
      return { opacity: o, transform: `translateY(${(1 - p) * 70}px)` }
    case 'slide-down':
      return { opacity: o, transform: `translateY(${(1 - p) * -70}px)` }
    case 'slide-left':
      return { opacity: o, transform: `translateX(${(1 - p) * -110}px)` }
    case 'slide-right':
      return { opacity: o, transform: `translateX(${(1 - p) * 110}px)` }
    case 'drop':
      return { opacity: o, transform: `translateY(${(1 - p) * -130}px)` }
    case 'zoom':
      return { opacity: o, transform: `scale(${1 + 0.9 * (1 - p)})` }
    case 'blur':
      return { opacity: lin, transform: `scale(${1 + 0.08 * (1 - p)})`, filter: `blur(${Math.max(0, (1 - lin) * 14)}px)` }
    case 'rotate':
      return { opacity: o, transform: `rotate(${(1 - p) * -14}deg) scale(${0.7 + 0.3 * p})` }
    case 'flicker': {
      if (lin >= 1) return { opacity: 1, transform: '' }
      const step = Math.floor(lin * 9)
      return { opacity: step % 2 === 0 ? 0.15 + 0.6 * lin : 1, transform: '' }
    }
    case 'wipe':
      return { opacity: 1, transform: '', clipPath: `inset(-20% ${Math.max(0, (1 - lin) * 100)}% -20% -20%)` }
  }
}

// Spring stiffness per entrance: drops and bounces overshoot more.
export const SPRING = {
  soft: { damping: 200 },
  pop: { damping: 11, stiffness: 220 },
  bounce: { damping: 8, stiffness: 180 },
  drop: { damping: 9, stiffness: 160 },
  default: { damping: 14, stiffness: 190 },
} as const

export const springFor = (kind: Entrance) =>
  kind === 'pop' || kind === 'zoom' ? SPRING.pop
    : kind === 'bounce' ? SPRING.bounce
      : kind === 'drop' ? SPRING.drop
        : kind === 'fade' || kind === 'soft' || kind === 'blur' ? SPRING.soft
          : SPRING.default

// Font size that fits `text` into `width` px, given a rough average glyph
// width (preset.charW) — long words shrink instead of running off frame.
export function fitSize(text: string, size: number, width: number, charW: number, tracking = 0): number {
  const n = Math.max(1, [...text].length)
  const need = n * size * (charW + tracking)
  return need > width ? Math.floor((size * width) / need) : size
}

// Characters of `w` shown at time t for a per-character reveal: typed out
// over the word's own duration (at most 0.6 s, at least 25 ms a letter).
export function charsShown(w: Word, t: number): number {
  const n = [...w.text].length
  if (t < w.start) return 0
  const span = Math.min(0.6, Math.max(0.025 * n, w.end - w.start))
  return Math.min(n, Math.floor(((t - w.start) / span) * n) + 1)
}
