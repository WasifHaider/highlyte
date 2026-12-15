import { useMemo } from 'react'
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion'
import { sizeFor } from '../constants'
import { fontFor, weightFor } from '../fonts'
import { captionBox } from '../lib/safe'
import type { ClipStyle, Word } from '../schema'
import { pageAt, paginate, type Page } from './paginate'
import { presetFor } from './presets'
import { StyledCaptions } from './Styled'

type Props = {
  words: Word[]
  preset: ClipStyle['captionPreset'] | string
  accent: string
  position: ClipStyle['captionPosition']
  font?: string
  // 'preset' (or missing): the preset's own font; a brand font id: that.
  captionFont?: string
  aspect?: string
}

const OUTLINE = { WebkitTextStroke: '12px black', paintOrder: 'stroke fill' } as const

// Every style is a row in presets.ts. The three from before the table
// (karaoke, pop, clean) keep their original code below and the brand font,
// so old clips render exactly as they did; all others go through
// StyledCaptions.
export const Captions: React.FC<Props> = props => {
  const p = presetFor(props.preset)
  if (p.legacy) return <LegacyCaptions {...props} preset={p.legacy} />
  const brand = props.captionFont && props.captionFont !== 'preset' ? fontFor(props.captionFont) : null
  return (
    <StyledCaptions words={props.words} preset={p} accent={props.accent} position={props.position} aspect={props.aspect}
      brandFamily={brand?.fontFamily ?? null} brandWeight={brand ? (w: number) => weightFor(brand, w) : undefined} />
  )
}

const LEGACY = {
  karaoke: { maxWords: 4, maxChars: 28 },
  pop: { maxWords: 2, maxChars: 12 },
  clean: { maxWords: 14, maxChars: 84 },
} as const

const LegacyCaptions: React.FC<Props & { preset: keyof typeof LEGACY }> = ({ words, preset, accent, position, font, captionFont, aspect }) => {
  const f = fontFor(captionFont && captionFont !== 'preset' ? captionFont : font)
  const frame = useCurrentFrame()
  const { fps } = useVideoConfig()
  const t = frame / fps
  const { maxWords, maxChars } = LEGACY[preset]
  const pages = useMemo(() => paginate(words, maxWords, maxChars), [words, maxWords, maxChars])
  const page = pageAt(pages, t)
  if (!page) return null

  // Inside the platform safe area (lib/safe.ts): clear of the right-hand
  // buttons, and lower captions grow upward from above the description.
  const box = captionBox(position, aspect, sizeFor(aspect))
  const place = 'centered' in box
    ? { top: box.top, transform: 'translateY(-50%)' }
    : { bottom: box.bottom }
  return (
    <AbsoluteFill>
      <div style={{
        position: 'absolute', left: box.left, right: box.right, ...place,
        display: 'flex', justifyContent: 'center', textAlign: 'center', fontFamily: f.fontFamily,
      }}>
        {preset === 'karaoke' && <Karaoke page={page} t={t} accent={accent} weight={weightFor(f, 900)} />}
        {preset === 'pop' && <Pop page={page} frame={frame} fps={fps} accent={accent} weight={weightFor(f, 900)} />}
        {preset === 'clean' && <Clean page={page} t={t} weight={weightFor(f, 700)} />}
      </div>
    </AbsoluteFill>
  )
}

const Karaoke: React.FC<{ page: Page; t: number; accent: string; weight: number }> = ({ page, t, accent, weight }) => (
  <div style={{ fontSize: 84, fontWeight: weight, lineHeight: 1.1, textTransform: 'uppercase', color: 'white', ...OUTLINE }}>
    {page.words.map((w, i) => (
      <span key={i} style={{ color: t >= w.start && t < w.end ? accent : 'white' }}>
        {w.text}{i < page.words.length - 1 ? ' ' : ''}
      </span>
    ))}
  </div>
)

const Pop: React.FC<{ page: Page; frame: number; fps: number; accent: string; weight: number }> = ({ page, frame, fps, accent, weight }) => {
  const s = spring({ frame: frame - Math.round(page.start * fps), fps, config: { damping: 12, stiffness: 200 } })
  return (
    <div style={{
      fontSize: 120, fontWeight: weight, lineHeight: 1.05, textTransform: 'uppercase',
      transform: `scale(${0.8 + 0.2 * s})`, ...OUTLINE, WebkitTextStroke: '14px black',
    }}>
      {page.words.map((w, i) => (
        <span key={i} style={{ color: w.emphasis ? accent : 'white' }}>
          {w.text}{i < page.words.length - 1 ? ' ' : ''}
        </span>
      ))}
    </div>
  )
}

const Clean: React.FC<{ page: Page; t: number; weight: number }> = ({ page, t, weight }) => {
  const opacity = interpolate(t, [page.start, page.start + 0.15, page.end + 0.15, page.end + 0.3], [0, 1, 1, 0], {
    extrapolateLeft: 'clamp', extrapolateRight: 'clamp',
  })
  return (
    <div style={{
      maxWidth: '100%', fontSize: 56, fontWeight: weight, lineHeight: 1.25, color: 'white', opacity,
      textShadow: '0 4px 16px rgba(0,0,0,0.85)',
    }}>
      {page.words.map(w => w.text).join(' ')}
    </div>
  )
}
