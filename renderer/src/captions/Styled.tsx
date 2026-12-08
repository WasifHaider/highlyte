import type { CSSProperties } from 'react'
import { useMemo } from 'react'
import { AbsoluteFill, interpolate, random, spring, useCurrentFrame, useVideoConfig } from 'remotion'
import { sizeFor } from '../constants'
import { captionBox } from '../lib/safe'
import type { Word } from '../schema'
import { charsShown, emphasisLevel, entranceMotion, fitSize, pickEntrance, springFor, type Motion } from './anim'
import { captionFamily, captionWeight, useCaptionFonts } from './captionFonts'
import { paginate, pageAt, type Page } from './paginate'
import { colour, presetFonts, withAccent, type CaptionPresetDef, type Entrance } from './presets'

type Props = {
  words: Word[]
  preset: CaptionPresetDef
  accent: string
  position: 'lower' | 'middle'
  aspect?: string
  // A brand font chosen over the preset's own (style.captionFont).
  brandFamily?: string | null
  brandWeight?: (want: number) => number
}

const clamp = { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' } as const
const LINGER = 0.3

// Index of the page on screen at t and when it leaves (pageAt's rule).
function pageWindow(pages: Page[], t: number, linger: number): { index: number; until: number } {
  const page = pageAt(pages, t, linger)
  if (!page) return { index: -1, until: 0 }
  const index = pages.indexOf(page)
  const next = pages[index + 1]
  return { index, until: next ? Math.min(next.start, page.end + linger) : page.end + linger }
}

const motionStyle = (m: Motion): CSSProperties => ({
  opacity: m.opacity, transform: m.transform || undefined, filter: m.filter, clipPath: m.clipPath,
})

export const StyledCaptions: React.FC<Props> = ({ words, preset: p, accent, position, aspect, brandFamily, brandWeight }) => {
  const frame = useCurrentFrame()
  const { fps } = useVideoConfig()
  const t = frame / fps
  useCaptionFonts(brandFamily ? [] : presetFonts(p))
  const pages = useMemo(() => paginate(words, p.maxWords, p.maxChars), [words, p.maxWords, p.maxChars])
  // Global index of each page's first word, for alternating colours.
  const firstIndex = useMemo(() => {
    let n = 0
    return pages.map(pg => {
      const i = n
      n += pg.words.length
      return i
    })
  }, [pages])
  const linger = p.linger ?? LINGER
  const { index, until } = pageWindow(pages, t, linger)
  const size = sizeFor(aspect)
  const letterbox = p.letterbox
    ? <>
      <div style={{ position: 'absolute', left: 0, right: 0, top: 0, height: size.height * 0.07, background: 'black' }} />
      <div style={{ position: 'absolute', left: 0, right: 0, bottom: 0, height: size.height * 0.07, background: 'black' }} />
    </>
    : null
  if (index < 0) return letterbox ? <AbsoluteFill>{letterbox}</AbsoluteFill> : null
  const page = pages[index]

  const family = brandFamily ?? captionFamily(p.font) ?? undefined
  const weight = brandFamily ? (brandWeight?.(p.weight) ?? p.weight) : captionWeight(p.font, p.weight)
  const box = captionBox(position, aspect, size)
  const place: CSSProperties = 'centered' in box ? { top: box.top, transform: 'translateY(-50%)' } : { bottom: box.bottom }
  const padX = p.box && p.box.mode !== 'word' ? (p.box.padX ?? 0) : 0
  const avail = size.width - box.left - box.right - padX * 2 - 24
  const entranceS = p.entranceS ?? 0.25
  const tracking = p.tracking ?? 0

  const pageTilt = typeof p.tilt === 'number' ? p.tilt
    : p.tilt ? (random(`tilt-${page.start}`) * 2 - 1) * p.tilt.random : 0
  const exitOpacity = p.exitFade ? interpolate(t, [until - p.exitFade, until], [1, 0], clamp) : 1

  // A page reveal without stagger animates the whole page at once.
  const pageKind = pickEntrance(p, `page-${page.start}`)
  const perWord = p.reveal !== 'page' || (p.stagger ?? 0) > 0
  const progress = (kind: Entrance, at: number) => {
    const local = t - at
    const lin = Math.min(1, Math.max(0, local / entranceS))
    const sp = spring({ frame: Math.max(0, Math.round(local * fps)), fps, config: springFor(kind), durationInFrames: Math.max(1, Math.round(entranceS * fps * 1.6)) })
    return { lin, sp }
  }
  let pageMotion: Motion = { opacity: 1, transform: '' }
  if (!perWord) {
    const { lin, sp } = progress(pageKind, page.start)
    pageMotion = entranceMotion(pageKind, sp, lin)
  }

  // The last word that has started, for the typing cursor.
  let lastStarted = -1
  page.words.forEach((w, i) => { if (t >= w.start) lastStarted = i })

  let prevKind: Entrance | undefined
  const items = page.words.map((w, i) => {
    const level = emphasisLevel(w)
    const key = p.key && level >= p.key.level ? p.key : null
    const active = t >= w.start && t < w.end
    const shownAt = p.reveal === 'page' ? page.start + i * (p.stagger ?? 0) : w.start
    const visible = p.reveal === 'page' || t >= w.start - 1e-3
    const kind = p.reveal === 'word' ? pickEntrance(p, `w-${w.start}-${i}`, prevKind) : pageKind
    prevKind = kind
    const upper = key?.upper ?? p.upper
    let text = upper ? w.text.toUpperCase() : w.text
    let hiddenTail = ''
    if (p.reveal === 'char') {
      const n = charsShown(w, t)
      const chars = [...text]
      hiddenTail = chars.slice(n).join('')
      text = chars.slice(0, n).join('')
    }
    const scale = key?.scale ?? 1
    const keyFamily = key?.font ? captionFamily(key.font) ?? family : family
    const keyWeight = key?.font ? captionWeight(key.font, 400) : weight
    const fontSize = fitSize(text + hiddenTail, p.size * scale, avail, key?.font ? 0.55 : p.charW, tracking)
    let color = colour(p.color, accent)
    if (p.alternate && (firstIndex[index] + i) % 2 === 1) color = colour(p.alternate, accent)
    if (p.active === 'color' && active) color = colour(p.activeColor ?? 'accent', accent)
    if (key?.color) color = colour(key.color, accent)
    const style: CSSProperties = {
      display: 'inline-block', fontSize, fontFamily: keyFamily, fontWeight: keyWeight, color,
      fontStyle: key?.italic || p.italic ? 'italic' : undefined,
      whiteSpace: 'pre', position: 'relative',
    }
    if (p.stroke) Object.assign(style, { WebkitTextStroke: `${p.stroke.width}px ${p.stroke.color}`, paintOrder: 'stroke fill' })
    if (p.shadow) style.textShadow = withAccent(p.shadow, accent)
    if (p.gradient && !key?.color) {
      Object.assign(style, {
        backgroundImage: `linear-gradient(180deg, ${colour(p.gradient[0], accent)}, ${colour(p.gradient[1], accent)})`,
        WebkitBackgroundClip: 'text', backgroundClip: 'text', color: 'transparent', WebkitTextFillColor: 'transparent',
        padding: '0 0.04em',
      })
    }
    if (p.active === 'box' && active) {
      Object.assign(style, {
        background: colour(p.activeColor ? 'accent' : 'accent', accent), color: colour(p.activeColor, accent) ?? '#111',
        borderRadius: 12, padding: '0 14px', textShadow: 'none',
      })
    }
    if (p.active === 'dim' && !active) Object.assign(style, { opacity: 0.35, filter: 'blur(1.5px)' })
    if (key?.marker) {
      const m = Math.min(1, Math.max(0, (t - Math.max(page.start, w.start - 0.15)) / 0.25))
      Object.assign(style, {
        backgroundImage: `linear-gradient(100deg, transparent 1%, ${colour(key.marker, accent)} 3%, ${colour(key.marker, accent)} 97%, transparent 99%)`,
        backgroundRepeat: 'no-repeat', backgroundSize: `${m * 100}% 78%`, backgroundPosition: 'left 62%',
        color: m > 0.5 ? colour(key.textColor, accent) ?? color : color, textShadow: m > 0.5 ? 'none' : style.textShadow,
        padding: '0 10px', margin: '0 -4px',
      })
    }
    if (key?.underline) {
      Object.assign(style, {
        textDecorationLine: 'underline', textDecorationColor: key.underline, textDecorationThickness: 7,
        textUnderlineOffset: 10,
      })
    }
    if (p.box?.mode === 'word') {
      Object.assign(style, {
        background: colour(p.box.bg, accent), padding: `${p.box.padY ?? 0}px ${p.box.padX ?? 0}px`,
        borderRadius: p.box.radius ?? 0, color: colour(p.box.color, accent) ?? style.color,
      })
    }
    const transforms: string[] = []
    if (key?.tilt) transforms.push(`rotate(${key.tilt}deg)`)
    let motion: Motion = { opacity: 1, transform: '' }
    if (perWord && visible && p.reveal !== 'char') {
      const { lin, sp } = progress(kind, shownAt)
      motion = entranceMotion(kind, sp, lin)
    }
    if (motion.transform) transforms.unshift(motion.transform)
    const ms = motionStyle(motion)
    const finalStyle: CSSProperties = {
      ...style, ...ms,
      opacity: (visible ? (ms.opacity as number) : 0) * (typeof style.opacity === 'number' ? style.opacity : 1),
      transform: transforms.length ? transforms.join(' ') : undefined,
      filter: [style.filter, ms.filter].filter(Boolean).join(' ') || undefined,
    }
    const cursor = p.cursor && i === lastStarted && Math.floor(t * 2.5) % 2 === 0
    return (
      <span key={i} style={finalStyle}>
        {text}
        {hiddenTail ? <span style={{ opacity: 0 }}>{hiddenTail}</span> : null}
        {cursor ? <span style={{ position: 'absolute', marginLeft: 4, opacity: 0.9 }}>▍</span> : null}
      </span>
    )
  })

  const lineHeight = p.lineHeight ?? 1.15
  const align = p.align ?? 'center'
  const body = p.stack
    ? items.map((el, i) => <div key={i} style={{ textAlign: align, lineHeight }}>{el}</div>)
    : items.flatMap((el, i) => (i < items.length - 1 ? [el, ' '] : [el]))

  let inner: React.ReactNode = (
    <>
      {p.prefix ? <span style={{ opacity: 0.8 }}>{p.prefix}</span> : null}
      {body}
    </>
  )
  if (p.box?.mode === 'line') {
    inner = (
      <span style={{
        background: p.box.bg, padding: `${p.box.padY ?? 0}px ${p.box.padX ?? 0}px`, borderRadius: p.box.radius ?? 0,
        boxDecorationBreak: 'clone', WebkitBoxDecorationBreak: 'clone',
      }}>
        {inner}
      </span>
    )
  }
  const boxStyle: CSSProperties = {}
  if (p.box?.mode === 'page') {
    const L = p.size * lineHeight
    Object.assign(boxStyle, {
      display: 'inline-block', background: colour(p.box.bg, accent), borderRadius: p.box.radius ?? 0,
      padding: `${p.box.padY ?? 0}px ${p.box.padX ?? 0}px`, border: p.box.border, boxShadow: p.box.shadow,
      backdropFilter: p.box.blur ? `blur(${p.box.blur}px)` : undefined,
      WebkitBackdropFilter: p.box.blur ? `blur(${p.box.blur}px)` : undefined,
    })
    if (p.ruled) {
      Object.assign(boxStyle, {
        backgroundImage: `repeating-linear-gradient(to bottom, transparent 0px, transparent ${L - 4}px, rgba(47,107,255,0.28) ${L - 4}px, rgba(47,107,255,0.28) ${L}px)`,
        backgroundPosition: `0 ${p.box.padY ?? 0}px`,
      })
    }
  }
  const pageTransforms = [pageMotion.transform, pageTilt ? `rotate(${pageTilt}deg)` : ''].filter(Boolean).join(' ')
  return (
    <AbsoluteFill>
      {letterbox}
      <div style={{
        position: 'absolute', left: box.left, right: box.right, ...place,
        display: 'flex', justifyContent: align === 'left' ? 'flex-start' : 'center',
      }}>
        <div style={{
          ...boxStyle,
          fontFamily: family, fontWeight: weight, fontSize: p.size, lineHeight, letterSpacing: tracking ? `${tracking}em` : undefined,
          textAlign: align, color: colour(p.color, accent), maxWidth: '100%',
          opacity: pageMotion.opacity * exitOpacity, filter: [pageMotion.filter, p.dropShadow].filter(Boolean).join(' ') || undefined,
          clipPath: pageMotion.clipPath, transform: pageTransforms || undefined,
        }}>
          {inner}
        </div>
      </div>
    </AbsoluteFill>
  )
}
