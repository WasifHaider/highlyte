import { useMemo } from 'react'
import { AbsoluteFill, Easing, interpolate, Sequence, spring, useCurrentFrame, useVideoConfig } from 'remotion'
import { ClipComposition } from './ClipComposition'
import { fontFor, weightFor } from './fonts'
import { rankingTimeline, topNumber } from './lib/ranking'
import { safeFor } from './lib/safe'
import type { ClipStyle, RankingEntry, RankingProps } from './schema'

// A "Top N" countdown made of a job's moments: an intro title card, then per
// entry a punchy full-screen rank card ("#3" and its label) that wipes away
// into the clip, which plays with a rank badge and its label in the corner,
// and an optional outro. Each clip is drawn by ClipComposition with its own
// captions, layout and framing, so a ranking entry looks like its clip.

const TITLE_FONT = fontFor('anton')
const LABEL_FONT = fontFor('montserrat')
const INK = '#0B0B0B'

const clamp = { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' } as const

// Black or white text, whichever reads on the accent.
export function inkOn(hex: string): string {
  const n = parseInt(hex.slice(1), 16)
  const [r, g, b] = [(n >> 16) & 255, (n >> 8) & 255, n & 255]
  return 0.299 * r + 0.587 * g + 0.114 * b > 150 ? INK : '#FFFFFF'
}

const Intro: React.FC<{ title: string; count: number; accent: string; wide: boolean }> = ({ title, count, accent, wide }) => {
  const frame = useCurrentFrame()
  const { fps, durationInFrames, width } = useVideoConfig()
  const pop = spring({ frame, fps, config: { damping: 11, stiffness: 140 } })
  const sub = spring({ frame: frame - 8, fps, config: { damping: 16 } })
  const out = interpolate(frame, [durationInFrames - 6, durationInFrames], [1, 0], clamp)
  const n = topNumber(title) ?? count
  const rest = title.replace(/^\s*top\s*\d{1,2}\s*/i, '').trim() || title
  const big = wide ? 300 : 360
  return (
    <AbsoluteFill style={{ background: 'radial-gradient(circle at 50% 40%, #1d1d1d 0%, ' + INK + ' 70%)', opacity: out }}>
      {[0, 1, 2].map(i => (
        <div key={i} style={{
          position: 'absolute', left: -width * 0.2, width: width * 1.4, height: 40 + i * 24, top: (wide ? 120 : 360) + i * (wide ? 300 : 520),
          background: accent, opacity: 0.12 + i * 0.05, transform: 'rotate(-8deg) translateX(' + interpolate(frame, [0, 60], [i % 2 ? 200 : -200, 0], clamp) + 'px)',
        }} />
      ))}
      <AbsoluteFill style={{ alignItems: 'center', justifyContent: 'center', flexDirection: 'column', padding: wide ? '0 160px' : '0 80px' }}>
        <div style={{
          fontFamily: TITLE_FONT.fontFamily, fontWeight: weightFor(TITLE_FONT, 400), color: accent, fontSize: wide ? 120 : 140,
          letterSpacing: 8, transform: 'translateY(' + (1 - pop) * -80 + 'px)', opacity: pop,
        }}>TOP</div>
        <div style={{
          fontFamily: TITLE_FONT.fontFamily, fontWeight: weightFor(TITLE_FONT, 400), color: '#FFFFFF', fontSize: big, lineHeight: 0.9,
          transform: 'scale(' + (0.4 + 0.6 * pop) + ') rotate(' + (1 - pop) * -12 + 'deg)', textShadow: '0 12px 0 ' + accent,
        }}>{n}</div>
        <div style={{
          marginTop: 40, fontFamily: TITLE_FONT.fontFamily, fontWeight: weightFor(TITLE_FONT, 400), color: '#FFFFFF',
          fontSize: wide ? 84 : 92, lineHeight: 1.05, textAlign: 'center', textTransform: 'uppercase',
          opacity: sub, transform: 'translateY(' + (1 - sub) * 60 + 'px)',
        }}>{rest}</div>
      </AbsoluteFill>
    </AbsoluteFill>
  )
}

// The full-screen card before an entry: an accent panel slams in, the rank
// number punches from big to its size, and the panel wipes up off the clip.
const RankCard: React.FC<{ entry: RankingEntry; accent: string; showLabel: boolean; overlap: number; wide: boolean }> = ({ entry, accent, showLabel, overlap, wide }) => {
  const frame = useCurrentFrame()
  const { fps, durationInFrames } = useVideoConfig()
  const ink = inkOn(accent)
  // A hard cut in (no black gap after the previous clip), a slam, then a wipe out.
  const slam = interpolate(frame, [0, 4], [1.12, 1], { ...clamp, easing: Easing.out(Easing.cubic) })
  const exitFrom = durationInFrames - Math.max(4, overlap)
  const wipeOut = interpolate(frame, [exitFrom, durationInFrames], [0, -100], { ...clamp, easing: Easing.in(Easing.cubic) })
  const punch = spring({ frame: frame - 3, fps, config: { damping: 9, stiffness: 180, mass: 0.6 } })
  const shake = frame >= 3 && frame < 9 ? Math.sin(frame * 2.4) * (9 - frame) * 2 : 0
  const label = spring({ frame: frame - 9, fps, config: { damping: 14 } })
  return (
    <AbsoluteFill style={{ transform: 'translateY(' + wipeOut + '%)' }}>
      <AbsoluteFill style={{ background: accent }} />
      <AbsoluteFill style={{ background: 'repeating-linear-gradient(-12deg, rgba(0,0,0,0.06) 0 40px, transparent 40px 80px)', transform: 'scale(' + slam + ')' }} />
      <AbsoluteFill style={{ alignItems: 'center', justifyContent: 'center', flexDirection: 'column', padding: '0 90px' }}>
        <div style={{
          fontFamily: TITLE_FONT.fontFamily, fontWeight: weightFor(TITLE_FONT, 400), color: ink, lineHeight: 0.85,
          fontSize: wide ? 380 : 460, transform: 'translateX(' + shake + 'px) scale(' + (2.2 - 1.2 * punch) + ')',
        }}>#{entry.rank}</div>
        {showLabel && entry.label ? (
          <div style={{
            marginTop: 36, fontFamily: LABEL_FONT.fontFamily, fontWeight: weightFor(LABEL_FONT, 900), color: ink,
            fontSize: wide ? 64 : 72, lineHeight: 1.1, textAlign: 'center', textTransform: 'uppercase',
            opacity: label, transform: 'translateY(' + (1 - label) * 40 + 'px)', maxWidth: wide ? 1400 : 900,
          }}>{entry.label}</div>
        ) : null}
      </AbsoluteFill>
    </AbsoluteFill>
  )
}

// On the clip: the rank badge, with the label beside it for the first
// seconds, in the platform-safe top-left corner.
const Badge: React.FC<{ entry: RankingEntry; accent: string; showLabel: boolean; aspect: string }> = ({ entry, accent, showLabel, aspect }) => {
  const frame = useCurrentFrame()
  const { fps } = useVideoConfig()
  const safe = safeFor(aspect)
  const ink = inkOn(accent)
  const pop = spring({ frame, fps, config: { damping: 12, stiffness: 160 } })
  const labelIn = spring({ frame: frame - 4, fps, config: { damping: 16 } })
  const labelOut = interpolate(frame, [fps * 3.2, fps * 3.6], [1, 0], clamp)
  return (
    <AbsoluteFill style={{ pointerEvents: 'none' }}>
      <div style={{ position: 'absolute', top: safe.top, left: safe.left, display: 'flex', alignItems: 'center', gap: 18 }}>
        <div style={{
          background: accent, color: ink, borderRadius: 22, padding: '6px 26px 0', fontFamily: TITLE_FONT.fontFamily,
          fontWeight: weightFor(TITLE_FONT, 400), fontSize: 110, lineHeight: 1.05, boxShadow: '0 10px 30px rgba(0,0,0,0.45)',
          transform: 'scale(' + pop + ') rotate(' + (1 - pop) * -20 + 'deg)', transformOrigin: 'left center',
        }}>#{entry.rank}</div>
        {showLabel && entry.label ? (
          <div style={{
            background: 'rgba(0,0,0,0.72)', color: '#FFFFFF', borderRadius: 16, padding: '14px 24px', fontFamily: LABEL_FONT.fontFamily,
            fontWeight: weightFor(LABEL_FONT, 800), fontSize: 46, lineHeight: 1.1, maxWidth: 620, textTransform: 'uppercase',
            opacity: labelIn * labelOut, transform: 'translateX(' + (1 - labelIn) * -30 + 'px)',
          }}>{entry.label}</div>
        ) : null}
      </div>
    </AbsoluteFill>
  )
}

const Outro: React.FC<{ text: string; accent: string; wide: boolean }> = ({ text, accent, wide }) => {
  const frame = useCurrentFrame()
  const { fps } = useVideoConfig()
  const pop = spring({ frame, fps, config: { damping: 12 } })
  return (
    <AbsoluteFill style={{ background: INK, alignItems: 'center', justifyContent: 'center', padding: wide ? '0 200px' : '0 90px' }}>
      <div style={{
        fontFamily: TITLE_FONT.fontFamily, fontWeight: weightFor(TITLE_FONT, 400), color: '#FFFFFF', fontSize: wide ? 110 : 120,
        lineHeight: 1.05, textAlign: 'center', textTransform: 'uppercase', transform: 'scale(' + (0.6 + 0.4 * pop) + ')', opacity: pop,
        textShadow: '0 10px 0 ' + accent,
      }}>{text}</div>
    </AbsoluteFill>
  )
}

export const RankingComposition: React.FC<RankingProps> = (props) => {
  const { fps } = useVideoConfig()
  const tl = useMemo(() => rankingTimeline(props.entries, fps, props), [props, fps])
  const wide = props.aspect === '16:9'
  const overlap = tl.entries.length ? tl.entries[0].cardFrom + tl.entries[0].cardFrames - tl.entries[0].clipFrom : 0
  return (
    <AbsoluteFill style={{ backgroundColor: INK }}>
      {tl.introFrames > 0 ? (
        <Sequence durationInFrames={tl.introFrames} name="Intro">
          <Intro title={props.title} count={props.entries.length} accent={props.accent} wide={wide} />
        </Sequence>
      ) : null}
      {props.entries.map((e, i) => {
        const t = tl.entries[i]
        return (
          <Sequence key={'clip-' + i} from={t.clipFrom} durationInFrames={t.clipFrames} premountFor={fps} name={'#' + e.rank}>
            <ClipComposition spec={e.spec} style={e.style as unknown as ClipStyle} posterUrl={e.posterUrl} shotsUrl={e.shotsUrl} />
            <Badge entry={e} accent={props.accent} showLabel={props.showLabels} aspect={props.aspect} />
          </Sequence>
        )
      })}
      {props.entries.map((e, i) => {
        const t = tl.entries[i]
        return (
          <Sequence key={'card-' + i} from={t.cardFrom} durationInFrames={t.cardFrames} name={'Card #' + e.rank}>
            <RankCard entry={e} accent={props.accent} showLabel={props.showLabels} overlap={overlap} wide={wide} />
          </Sequence>
        )
      })}
      {tl.outroFrames > 0 ? (
        <Sequence from={tl.outroFrom} durationInFrames={tl.outroFrames} name="Outro">
          <Outro text={props.outroText || 'Which one was your #1?'} accent={props.accent} wide={wide} />
        </Sequence>
      ) : null}
    </AbsoluteFill>
  )
}
