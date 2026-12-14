// Ranking videos ("Top 5 Oops Moments"): where each part sits on the
// timeline. Mirrors backend/pipeline/ranking.py (INTRO_S, CARD_S,
// CARD_OVERLAP_S, OUTRO_S, total_seconds), which sizes Lambda renders and
// shows the length in the editor; the composition uses these frames.
import { clipFrames } from './tighten'
import type { ClipSpec } from '../schema'

export const INTRO_S = 2.2
export const CARD_S = 1.0          // the full-screen "#3" card before each entry
export const CARD_OVERLAP_S = 0.2  // the entry starts under the card's exit
export const OUTRO_S = 2.0
export const SHORTS_WARN_S = 60    // Shorts / TikTok / Reels: warn when longer

export type EntryTiming = {
  rank: number
  cardFrom: number   // frames
  cardFrames: number
  clipFrom: number
  clipFrames: number
}

export type RankingTimeline = {
  introFrames: number
  entries: EntryTiming[]
  outroFrom: number
  outroFrames: number
  total: number
}

type EntryLike = { rank: number; spec: ClipSpec; style: { tighten?: string } }

export function rankingTimeline(
  entries: EntryLike[], fps: number, opts: { showIntro?: boolean; showOutro?: boolean } = {},
): RankingTimeline {
  const introFrames = opts.showIntro === false ? 0 : Math.round(INTRO_S * fps)
  const cardFrames = Math.round(CARD_S * fps)
  const overlap = Math.min(cardFrames, Math.round(CARD_OVERLAP_S * fps))
  let cursor = introFrames
  const out: EntryTiming[] = entries.map((e) => {
    const frames = clipFrames(e.spec, e.style.tighten)
    const t: EntryTiming = { rank: e.rank, cardFrom: cursor, cardFrames, clipFrom: cursor + cardFrames - overlap, clipFrames: frames }
    cursor = t.clipFrom + frames
    return t
  })
  const outroFrames = opts.showOutro ? Math.round(OUTRO_S * fps) : 0
  return { introFrames, entries: out, outroFrom: cursor, outroFrames, total: Math.max(1, cursor + outroFrames) }
}

/** The countdown's length in seconds, without tightening (backend total_seconds). */
export function rankingSeconds(lengths: number[], showIntro = true, showOutro = false): number {
  let t = (showIntro ? INTRO_S : 0) + (showOutro ? OUTRO_S : 0)
  for (const l of lengths) t += CARD_S - CARD_OVERLAP_S + l
  return Math.round(t * 100) / 100
}

/** "Top 5" from a title, for the intro's big number; null when there isn't one. */
export function topNumber(title: string): number | null {
  const m = /\btop\s*(\d{1,2})\b/i.exec(title)
  return m ? Number(m[1]) : null
}
