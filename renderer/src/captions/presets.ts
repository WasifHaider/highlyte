// Every caption style as one row of data. Captions.tsx draws any row with a
// few shared primitives (text style, container box, per-word entrance,
// active-word and key-word highlight, reveal mode), so a new style is a new
// row, not new code. The Vue picker imports this same table (groups,
// labels, sample CSS), so the editor and the render never disagree.
//
// Ids are stable: they are stored in clip styles (backend/spec.py
// CaptionPreset mirrors CAPTION_PRESET_IDS). "karaoke", "clean" and the
// hidden "pop" are the three styles from before the table; they still draw
// with their original code path and the brand font, so old clips and their
// cached exports look exactly as they did.

export type CaptionGroup = 'loud' | 'box' | 'calm'

export type CaptionFontId =
  | 'brand' | 'anton' | 'montserrat' | 'courier-prime' | 'archivo-black' | 'orbitron' | 'luckiest-guy'
  | 'outfit' | 'poppins' | 'rubik' | 'inter' | 'bangers' | 'jetbrains-mono' | 'playfair' | 'patrick-hand'
  | 'oswald' | 'titan-one' | 'caveat' | 'lora' | 'fraunces' | 'gaegu' | 'pacifico' | 'cinzel' | 'bungee'

export type Entrance =
  | 'none' | 'fade' | 'soft' | 'pop' | 'slide-up' | 'slide-down' | 'slide-left' | 'slide-right'
  | 'drop' | 'zoom' | 'blur' | 'rotate' | 'flicker' | 'wipe' | 'bounce'

// Colours may be a CSS colour or a token: 'accent' (the clip's accent) or
// 'accent2' (a fixed pink partner for gradients and duo styles).
export type Colour = string

export type BoxDef = {
  // page: one box around the whole page; line: a box behind each wrapped
  // line; word: a box behind each word.
  mode: 'page' | 'line' | 'word'
  bg: string
  color?: Colour
  radius?: number
  padX?: number
  padY?: number
  blur?: number // backdrop-filter blur, px
  border?: string
  shadow?: string
}

export type KeyDef = {
  // Which emphasis level counts as a key word: 1 = any marked word, 2 =
  // only the strongest (one or two per page).
  level: 1 | 2
  color?: Colour
  scale?: number
  italic?: boolean
  font?: CaptionFontId
  tilt?: number
  upper?: boolean
  marker?: Colour // a skewed highlighter swipe behind the word
  underline?: Colour
  textColor?: Colour // text colour on a marker
}

export type CaptionPresetDef = {
  id: string
  label: string
  group: CaptionGroup
  hidden?: boolean // kept for old clips, not offered in the picker
  legacy?: 'karaoke' | 'pop' | 'clean' // drawn by the original component
  font: CaptionFontId
  weight: number
  italic?: boolean
  upper?: boolean
  size: number // px at 1080 wide
  tracking?: number // em
  lineHeight?: number
  color: Colour
  gradient?: [Colour, Colour]
  stroke?: { width: number; color: string }
  shadow?: string // CSS text-shadow; ACCENT / ACCENT2 are replaced
  dropShadow?: string // CSS filter drop-shadow on the whole page
  box?: BoxDef
  active?: 'color' | 'box' | 'dim' // how the word being spoken stands out
  activeColor?: Colour
  key?: KeyDef
  reveal: 'page' | 'word' | 'char'
  stack?: boolean // one word per line, slots reserved so nothing reflows
  maxWords: number
  maxChars: number
  entrance: Entrance[] // one: always that; several: picked per word (seeded)
  entranceS?: number
  stagger?: number // s between words for page reveals
  exitFade?: number // s; 0 = cut
  linger?: number
  tilt?: number | { random: number } // degrees, fixed or ± random per page
  align?: 'center' | 'left'
  alternate?: Colour // every other word in this colour
  prefix?: string
  cursor?: boolean
  letterbox?: boolean
  ruled?: boolean
  charW: number // rough average glyph width / font size, to shrink long words
}

const STROKE = (width: number) => ({ width, color: 'black' })
const ALL_IN: Entrance[] = ['pop', 'slide-up', 'slide-left', 'slide-right', 'drop', 'zoom', 'blur', 'rotate']

export const CAPTION_PRESETS: CaptionPresetDef[] = [
  // LOUD
  {
    id: 'bold-pop', label: 'Bold pop', group: 'loud', font: 'anton', weight: 400, upper: true, size: 132,
    lineHeight: 1.0, color: 'white', stroke: STROKE(16), shadow: '0 8px 0 rgba(0,0,0,0.55)',
    key: { level: 1, color: 'accent', scale: 1.2 }, reveal: 'word', stack: true, maxWords: 3, maxChars: 16,
    entrance: ALL_IN, entranceS: 0.28, charW: 0.5,
  },
  {
    id: 'karaoke', label: 'Karaoke', group: 'loud', legacy: 'karaoke', font: 'brand', weight: 900, upper: true,
    size: 84, color: 'white', active: 'color', reveal: 'page', maxWords: 4, maxChars: 28, entrance: ['none'], charW: 0.7,
  },
  {
    id: 'typewriter', label: 'Typewriter', group: 'loud', font: 'courier-prime', weight: 700, size: 70,
    lineHeight: 1.2, color: 'white', shadow: '0 3px 0 #000, 0 0 18px rgba(0,0,0,0.8)', reveal: 'char', cursor: true,
    maxWords: 5, maxChars: 26, entrance: ['none'], key: { level: 2, color: 'accent' }, charW: 0.6,
  },
  {
    id: 'one-word', label: 'One word', group: 'loud', font: 'archivo-black', weight: 400, upper: true, size: 160,
    color: 'white', stroke: STROKE(16), key: { level: 1, color: 'accent', scale: 1.1 }, reveal: 'word',
    maxWords: 1, maxChars: 12, entrance: ['pop'], entranceS: 0.22, linger: 0.15, charW: 0.78,
  },
  {
    id: 'neon', label: 'Neon', group: 'loud', font: 'orbitron', weight: 800, upper: true, size: 92, lineHeight: 1.15,
    color: 'white', shadow: '0 0 6px ACCENT, 0 0 16px ACCENT, 0 0 34px ACCENT, 0 0 64px ACCENT',
    key: { level: 2, color: 'accent' }, reveal: 'page', maxWords: 3, maxChars: 18, entrance: ['flicker'],
    entranceS: 0.35, charW: 0.8,
  },
  {
    id: 'pop-3d', label: '3D pop', group: 'loud', font: 'luckiest-guy', weight: 400, upper: true, size: 120,
    lineHeight: 1.05, color: 'accent', stroke: STROKE(8),
    shadow: '2px 2px 0 #000, 4px 4px 0 #000, 6px 6px 0 #000, 8px 8px 0 #000, 10px 10px 0 #000, 12px 12px 0 #000',
    key: { level: 1, color: 'white', scale: 1.12 }, reveal: 'page', maxWords: 3, maxChars: 16,
    entrance: ['bounce'], entranceS: 0.35, tilt: -3, charW: 0.62,
  },
  {
    id: 'gradient', label: 'Gradient', group: 'loud', font: 'outfit', weight: 900, upper: true, size: 112,
    lineHeight: 1.05, color: 'white', gradient: ['accent', 'accent2'], dropShadow: 'drop-shadow(0 6px 10px rgba(0,0,0,0.6))',
    key: { level: 2, scale: 1.12 }, reveal: 'page', maxWords: 3, maxChars: 16, entrance: ['slide-up'],
    entranceS: 0.25, stagger: 0.06, charW: 0.66,
  },
  {
    id: 'beast', label: 'Beast', group: 'loud', font: 'rubik', weight: 900, italic: false, upper: true, size: 118,
    lineHeight: 1.02, color: 'white', stroke: STROKE(20), shadow: '0 12px 0 #000',
    key: { level: 1, color: '#FFE600', scale: 1.25 }, reveal: 'word', maxWords: 3, maxChars: 16,
    entrance: ['pop', 'zoom', 'bounce'], entranceS: 0.22, tilt: { random: 4 }, charW: 0.68,
  },
  // ON A BOX
  {
    id: 'boxed', label: 'Boxed', group: 'box', font: 'montserrat', weight: 800, size: 64, lineHeight: 1.2,
    color: 'white', box: { mode: 'page', bg: '#000', radius: 22, padX: 34, padY: 18 },
    key: { level: 2, color: 'accent' }, reveal: 'page', maxWords: 6, maxChars: 30, entrance: ['soft'], charW: 0.66,
  },
  {
    id: 'subtitle', label: 'Subtitle', group: 'box', font: 'inter', weight: 600, size: 52, lineHeight: 1.45,
    color: 'white', box: { mode: 'line', bg: 'rgba(0,0,0,0.6)', radius: 8, padX: 14, padY: 4 },
    reveal: 'page', maxWords: 12, maxChars: 60, entrance: ['fade'], entranceS: 0.12, exitFade: 0.1, charW: 0.56,
  },
  {
    id: 'highlight', label: 'Highlight', group: 'box', font: 'montserrat', weight: 800, upper: true, size: 76,
    lineHeight: 1.3, color: 'white', shadow: '0 4px 12px rgba(0,0,0,0.8)', active: 'box', activeColor: '#111',
    reveal: 'page', maxWords: 4, maxChars: 24, entrance: ['soft'], charW: 0.72,
  },
  {
    id: 'comic', label: 'Comic', group: 'box', font: 'bangers', weight: 400, upper: true, size: 96, tracking: 0.03,
    lineHeight: 1.05, color: '#111',
    box: { mode: 'page', bg: '#FFE14D', radius: 30, padX: 34, padY: 16, border: '6px solid #111', shadow: '12px 12px 0 #111' },
    key: { level: 1, color: '#E8202A', scale: 1.12 }, reveal: 'page', maxWords: 3, maxChars: 18,
    entrance: ['pop'], entranceS: 0.25, tilt: { random: 2 }, charW: 0.5,
  },
  {
    id: 'terminal', label: 'Terminal', group: 'box', font: 'jetbrains-mono', weight: 700, size: 56, lineHeight: 1.3,
    color: '#39FF7A', shadow: '0 0 10px rgba(57,255,122,0.55)',
    box: { mode: 'page', bg: 'rgba(8,12,9,0.92)', radius: 10, padX: 28, padY: 18, border: '2px solid rgba(57,255,122,0.4)' },
    key: { level: 2, color: 'white' }, reveal: 'char', prefix: '> ', cursor: true, maxWords: 5, maxChars: 28,
    entrance: ['none'], align: 'left', charW: 0.62,
  },
  {
    id: 'soft-glass', label: 'Soft glass', group: 'box', font: 'outfit', weight: 600, size: 62, lineHeight: 1.25,
    color: 'white',
    box: { mode: 'page', bg: 'rgba(255,255,255,0.16)', radius: 999, padX: 44, padY: 20, blur: 18,
      border: '1.5px solid rgba(255,255,255,0.38)', shadow: '0 10px 30px rgba(0,0,0,0.25)' },
    key: { level: 2, color: 'accent' }, reveal: 'page', maxWords: 5, maxChars: 26, entrance: ['soft'],
    entranceS: 0.22, exitFade: 0.12, charW: 0.56,
  },
  {
    id: 'magazine', label: 'Magazine', group: 'box', font: 'playfair', weight: 800, size: 82, lineHeight: 1.12,
    color: '#111', box: { mode: 'word', bg: 'accent', radius: 0, padX: 18, padY: 4 },
    key: { level: 2, italic: true }, reveal: 'word', stack: true, maxWords: 3, maxChars: 18, entrance: ['wipe'],
    entranceS: 0.22, align: 'left', charW: 0.6,
  },
  {
    id: 'highlighter', label: 'Highlighter', group: 'box', font: 'poppins', weight: 800, size: 72, lineHeight: 1.3,
    color: 'white', shadow: '0 4px 14px rgba(0,0,0,0.75)',
    key: { level: 1, marker: 'accent', textColor: '#111' }, reveal: 'page', maxWords: 4, maxChars: 24,
    entrance: ['soft'], charW: 0.66,
  },
  {
    id: 'paper', label: 'Paper', group: 'box', font: 'patrick-hand', weight: 400, size: 74, lineHeight: 1.15,
    color: '#222', box: { mode: 'page', bg: '#FAF6EA', radius: 6, padX: 34, padY: 18, shadow: '0 12px 24px rgba(0,0,0,0.35)' },
    key: { level: 2, color: '#D6336C' }, reveal: 'page', maxWords: 5, maxChars: 26, entrance: ['drop'],
    entranceS: 0.3, tilt: -1.5, charW: 0.48,
  },
  {
    id: 'label', label: 'Label', group: 'box', font: 'oswald', weight: 600, upper: true, size: 68, tracking: 0.12,
    lineHeight: 1.2, color: '#111', box: { mode: 'page', bg: 'accent', radius: 0, padX: 30, padY: 14 },
    key: { level: 2, color: 'white' }, reveal: 'page', maxWords: 4, maxChars: 22, entrance: ['wipe'], entranceS: 0.2,
    charW: 0.6,
  },
  {
    id: 'sticker', label: 'Sticker', group: 'box', font: 'titan-one', weight: 400, size: 104, lineHeight: 1.08,
    color: 'accent', stroke: { width: 18, color: 'white' }, dropShadow: 'drop-shadow(0 8px 0 rgba(0,0,0,0.9))',
    key: { level: 1, color: 'accent2', scale: 1.1 }, reveal: 'page', maxWords: 3, maxChars: 16,
    entrance: ['bounce'], entranceS: 0.3, tilt: { random: 4 }, charW: 0.62,
  },
  // CALM
  {
    id: 'clean', label: 'Clean', group: 'calm', legacy: 'clean', font: 'brand', weight: 700, size: 56, color: 'white',
    reveal: 'page', maxWords: 14, maxChars: 84, entrance: ['fade'], charW: 0.62,
  },
  {
    id: 'minimal', label: 'Minimal', group: 'calm', font: 'inter', weight: 500, size: 46, lineHeight: 1.35,
    color: 'white', shadow: '0 2px 10px rgba(0,0,0,0.7)', reveal: 'page', maxWords: 10, maxChars: 56,
    entrance: ['fade'], entranceS: 0.15, exitFade: 0.15, charW: 0.54,
  },
  {
    id: 'handwritten', label: 'Handwritten', group: 'calm', font: 'caveat', weight: 700, size: 84, lineHeight: 1.1,
    color: 'white', shadow: '0 3px 12px rgba(0,0,0,0.75)', key: { level: 2, color: 'accent' }, reveal: 'page',
    maxWords: 6, maxChars: 30, entrance: ['wipe'], entranceS: 0.35, charW: 0.42,
  },
  {
    id: 'serif', label: 'Serif', group: 'calm', font: 'lora', weight: 600, size: 58, lineHeight: 1.3, color: 'white',
    shadow: '0 3px 14px rgba(0,0,0,0.75)', reveal: 'page', maxWords: 9, maxChars: 48, entrance: ['fade'],
    entranceS: 0.2, exitFade: 0.15, charW: 0.55,
  },
  {
    id: 'quiet', label: 'Quiet', group: 'calm', font: 'outfit', weight: 400, size: 52, lineHeight: 1.35,
    color: 'rgba(255,255,255,0.78)', shadow: '0 2px 12px rgba(0,0,0,0.6)', reveal: 'page', maxWords: 9,
    maxChars: 48, entrance: ['fade'], entranceS: 0.5, exitFade: 0.35, linger: 0.45, charW: 0.52,
  },
  {
    id: 'editorial', label: 'Editorial', group: 'calm', font: 'fraunces', weight: 600, size: 64, lineHeight: 1.2,
    color: 'white', shadow: '0 3px 14px rgba(0,0,0,0.7)', key: { level: 1, color: 'accent', italic: true },
    reveal: 'page', maxWords: 7, maxChars: 36, entrance: ['soft'], entranceS: 0.25, exitFade: 0.12, charW: 0.56,
  },
  {
    id: 'notebook', label: 'Notebook', group: 'calm', font: 'gaegu', weight: 700, size: 70, lineHeight: 1.25,
    color: '#1F2A44', box: { mode: 'page', bg: '#FDFBF3', radius: 8, padX: 30, padY: 14, shadow: '0 10px 22px rgba(0,0,0,0.3)' },
    key: { level: 1, underline: '#2F6BFF' }, ruled: true, reveal: 'page', maxWords: 6, maxChars: 30,
    entrance: ['soft'], charW: 0.48,
  },
  {
    id: 'script-mix', label: 'Script mix', group: 'calm', font: 'montserrat', weight: 800, upper: true, size: 70,
    lineHeight: 1.2, color: 'white', shadow: '0 4px 14px rgba(0,0,0,0.75)',
    key: { level: 1, font: 'pacifico', upper: false, color: 'accent', scale: 1.35, tilt: -6 }, reveal: 'page',
    maxWords: 4, maxChars: 24, entrance: ['soft'], charW: 0.72,
  },
  {
    id: 'cinema', label: 'Cinema', group: 'calm', font: 'cinzel', weight: 500, upper: true, size: 54, tracking: 0.2,
    lineHeight: 1.4, color: 'white', shadow: '0 2px 12px rgba(0,0,0,0.8)', reveal: 'page', maxWords: 7, maxChars: 34,
    entrance: ['fade'], entranceS: 0.6, exitFade: 0.4, linger: 0.5, letterbox: true, charW: 0.82,
  },
  {
    id: 'lyric', label: 'Lyric', group: 'calm', font: 'poppins', weight: 700, size: 64, lineHeight: 1.25, color: 'white',
    shadow: '0 3px 12px rgba(0,0,0,0.6)', active: 'dim', reveal: 'page', maxWords: 6, maxChars: 30,
    entrance: ['slide-up'], entranceS: 0.3, charW: 0.64,
  },
  {
    id: 'duo', label: 'Duo', group: 'calm', font: 'montserrat', weight: 900, upper: true, size: 78, lineHeight: 1.15,
    color: 'white', stroke: STROKE(10), alternate: 'accent', reveal: 'page', maxWords: 4, maxChars: 22,
    entrance: ['pop'], entranceS: 0.22, charW: 0.74,
  },
  {
    id: 'retro', label: 'Retro', group: 'calm', font: 'bungee', weight: 400, upper: true, size: 80, lineHeight: 1.15,
    color: 'white', shadow: '6px 6px 0 #FF2BD6, -6px -6px 0 #00E5FF', key: { level: 2, color: 'accent' },
    reveal: 'page', maxWords: 3, maxChars: 18, entrance: ['slide-left'], entranceS: 0.22, charW: 0.78,
  },
  // Hidden: the old "Pop" style, so old clips render as before.
  {
    id: 'pop', label: 'Pop (classic)', group: 'loud', hidden: true, legacy: 'pop', font: 'brand', weight: 900,
    upper: true, size: 120, color: 'white', reveal: 'page', maxWords: 2, maxChars: 12, entrance: ['pop'], charW: 0.7,
  },
]

export const CAPTION_PRESET_IDS = CAPTION_PRESETS.map(p => p.id)

export const CAPTION_GROUPS: { id: CaptionGroup; label: string }[] = [
  { id: 'loud', label: 'LOUD' },
  { id: 'box', label: 'ON A BOX' },
  { id: 'calm', label: 'CALM' },
]

const BY_ID = new Map(CAPTION_PRESETS.map(p => [p.id, p]))

// Unknown ids (a newer style read by an older renderer) draw as Karaoke.
export const presetFor = (id: string | undefined): CaptionPresetDef => BY_ID.get(id ?? '') ?? BY_ID.get('karaoke')!

export const ACCENT2 = '#FF4D9D'

export function colour(c: Colour | undefined, accent: string): string | undefined {
  if (c === 'accent') return accent
  if (c === 'accent2') return ACCENT2
  return c
}

export const withAccent = (css: string | undefined, accent: string) =>
  css?.replaceAll('ACCENT2', ACCENT2).replaceAll('ACCENT', accent)

// The font families a preset needs, for the lazy loader (fonts.ts).
export function presetFonts(p: CaptionPresetDef): { id: CaptionFontId; weight: number; italic: boolean }[] {
  const out = [{ id: p.font, weight: p.weight, italic: Boolean(p.italic) }]
  if (p.key?.font) out.push({ id: p.key.font, weight: 400, italic: false })
  if (p.key?.italic) out.push({ id: p.font, weight: p.weight, italic: true })
  return out.filter(f => f.id !== 'brand')
}

const scalePx = (css: string, k: number) => css.replace(/(-?\d+(?:\.\d+)?)px/g, (_, n) => `${Math.round(Number(n) * k * 10) / 10}px`)

// A small static sample of a preset (for the picker's pill chips) as plain
// CSS with units, usable from Vue or React. `px` is the sample's font size;
// strokes, shadows and boxes shrink with it. `family` is the CSS font family
// (captionFonts.captionFamily), passed in so this table stays import-free.
export function sampleCss(p: CaptionPresetDef, accent: string, px: number, family: string | null): {
  wrap: Record<string, string>; text: Record<string, string>; key: Record<string, string>
} {
  const k = px / p.size
  const text: Record<string, string> = {
    fontFamily: family ?? 'inherit', fontWeight: String(p.weight), fontSize: `${px}px`, lineHeight: '1.05',
    color: colour(p.color, accent) ?? 'white', textTransform: p.upper ? 'uppercase' : 'none',
    letterSpacing: p.tracking ? `${p.tracking}em` : 'normal', whiteSpace: 'nowrap',
  }
  if (p.italic) text.fontStyle = 'italic'
  if (p.stroke) {
    text.webkitTextStroke = `${Math.max(1, p.stroke.width * k).toFixed(1)}px ${p.stroke.color}`
    text.paintOrder = 'stroke fill'
  }
  if (p.shadow) text.textShadow = scalePx(withAccent(p.shadow, accent) ?? '', k)
  if (p.gradient) {
    Object.assign(text, {
      backgroundImage: `linear-gradient(180deg, ${colour(p.gradient[0], accent)}, ${colour(p.gradient[1], accent)})`,
      webkitBackgroundClip: 'text', backgroundClip: 'text', color: 'transparent', webkitTextFillColor: 'transparent',
    })
  }
  const wrap: Record<string, string> = {}
  if (p.box) {
    Object.assign(wrap, {
      background: colour(p.box.bg, accent) ?? 'transparent', borderRadius: `${Math.min(999, (p.box.radius ?? 0) * k * 2)}px`,
      padding: `${Math.max(2, (p.box.padY ?? 0) * k * 1.5)}px ${Math.max(4, (p.box.padX ?? 0) * k * 1.5)}px`,
    })
    if (p.box.border) wrap.border = scalePx(p.box.border, Math.max(0.3, k * 1.5))
    if (p.box.blur) wrap.backdropFilter = `blur(${Math.max(2, p.box.blur * k)}px)`
  }
  if (p.tilt !== undefined) wrap.transform = `rotate(${typeof p.tilt === 'number' ? p.tilt : -p.tilt.random / 2}deg)`
  if (p.dropShadow) wrap.filter = scalePx(p.dropShadow, k)
  const key: Record<string, string> = {}
  const kd = p.key
  if (kd?.color) key.color = colour(kd.color, accent) ?? ''
  if (kd?.scale) key.fontSize = `${px * kd.scale}px`
  if (kd?.italic) key.fontStyle = 'italic'
  if (kd?.marker) Object.assign(key, { background: colour(kd.marker, accent) ?? '', color: colour(kd.textColor, accent) ?? '#111', padding: '0 3px', textShadow: 'none' })
  if (kd?.underline) Object.assign(key, { textDecoration: `underline ${kd.underline} 2px` })
  if (p.active === 'box') Object.assign(key, { background: accent, color: '#111', padding: '0 3px', borderRadius: '3px', textShadow: 'none' })
  if (p.active === 'color' || p.alternate) key.color = colour(p.alternate ?? p.activeColor ?? 'accent', accent) ?? accent
  if (p.box?.mode === 'word') Object.assign(text, { background: colour(p.box.bg, accent) ?? '', padding: '0 3px' })
  if (p.gradient && key.color) key.webkitTextFillColor = key.color
  return { wrap, text, key }
}
