import { useEffect } from 'react'
import { continueRender, delayRender } from 'remotion'
import type { CaptionFontId } from './presets'

// Caption fonts load lazily: only the families the clip's preset uses are
// fetched (one dynamic import each), so neither the Lambda bundle's start
// nor the browser Player pays for 30 families. A render waits for them with
// delayRender, so the first frame already has the right font.
type FontModule = {
  loadFont: (style?: string, options?: { weights?: string[]; subsets?: string[] }) => {
    fontFamily: string
    waitUntilDone: () => Promise<unknown>
  }
}

// Each family's loadFont has its own exact weight types; the loader only
// passes weights the entry lists.
const mod = (p: Promise<unknown>) => p as Promise<FontModule>

type Entry = { family: string; weights: number[]; italic?: boolean; load: () => Promise<FontModule> }

export const CAPTION_FONTS: Record<Exclude<CaptionFontId, 'brand'>, Entry> = {
  anton: { family: 'Anton', weights: [400], load: () => mod(import('@remotion/google-fonts/Anton')) },
  montserrat: { family: 'Montserrat', weights: [700, 800, 900], load: () => mod(import('@remotion/google-fonts/Montserrat')) },
  'courier-prime': { family: 'Courier Prime', weights: [400, 700], load: () => mod(import('@remotion/google-fonts/CourierPrime')) },
  'archivo-black': { family: 'Archivo Black', weights: [400], load: () => mod(import('@remotion/google-fonts/ArchivoBlack')) },
  orbitron: { family: 'Orbitron', weights: [700, 800, 900], load: () => mod(import('@remotion/google-fonts/Orbitron')) },
  'luckiest-guy': { family: 'Luckiest Guy', weights: [400], load: () => mod(import('@remotion/google-fonts/LuckiestGuy')) },
  outfit: { family: 'Outfit', weights: [400, 600, 800, 900], load: () => mod(import('@remotion/google-fonts/Outfit')) },
  poppins: { family: 'Poppins', weights: [700, 800], load: () => mod(import('@remotion/google-fonts/Poppins')) },
  rubik: { family: 'Rubik', weights: [800, 900], italic: true, load: () => mod(import('@remotion/google-fonts/Rubik')) },
  inter: { family: 'Inter', weights: [500, 600], load: () => mod(import('@remotion/google-fonts/Inter')) },
  bangers: { family: 'Bangers', weights: [400], load: () => mod(import('@remotion/google-fonts/Bangers')) },
  'jetbrains-mono': { family: 'JetBrains Mono', weights: [700], load: () => mod(import('@remotion/google-fonts/JetBrainsMono')) },
  playfair: { family: 'Playfair Display', weights: [800], italic: true, load: () => mod(import('@remotion/google-fonts/PlayfairDisplay')) },
  'patrick-hand': { family: 'Patrick Hand', weights: [400], load: () => mod(import('@remotion/google-fonts/PatrickHand')) },
  oswald: { family: 'Oswald', weights: [600], load: () => mod(import('@remotion/google-fonts/Oswald')) },
  'titan-one': { family: 'Titan One', weights: [400], load: () => mod(import('@remotion/google-fonts/TitanOne')) },
  caveat: { family: 'Caveat', weights: [700], load: () => mod(import('@remotion/google-fonts/Caveat')) },
  lora: { family: 'Lora', weights: [600], load: () => mod(import('@remotion/google-fonts/Lora')) },
  fraunces: { family: 'Fraunces', weights: [600], italic: true, load: () => mod(import('@remotion/google-fonts/Fraunces')) },
  gaegu: { family: 'Gaegu', weights: [700], load: () => mod(import('@remotion/google-fonts/Gaegu')) },
  pacifico: { family: 'Pacifico', weights: [400], load: () => mod(import('@remotion/google-fonts/Pacifico')) },
  cinzel: { family: 'Cinzel', weights: [500], load: () => mod(import('@remotion/google-fonts/Cinzel')) },
  bungee: { family: 'Bungee', weights: [400], load: () => mod(import('@remotion/google-fonts/Bungee')) },
}

export const captionFamily = (id: CaptionFontId): string | null =>
  id === 'brand' ? null : `"${CAPTION_FONTS[id].family}", sans-serif`

// The nearest weight the family ships, so the browser never fakes bold.
export function captionWeight(id: CaptionFontId, want: number): number {
  if (id === 'brand') return want
  const ws = CAPTION_FONTS[id].weights
  return ws.reduce((best, w) => (Math.abs(w - want) < Math.abs(best - want) ? w : best), ws[0])
}

const pending = new Map<string, Promise<void>>()

export function loadCaptionFont(id: CaptionFontId, weight: number, italic = false): Promise<void> {
  if (id === 'brand') return Promise.resolve()
  const entry = CAPTION_FONTS[id]
  const w = String(captionWeight(id, weight))
  const style = italic && entry.italic ? 'italic' : 'normal'
  const key = `${id}:${w}:${style}`
  let p = pending.get(key)
  if (!p) {
    p = entry.load()
      .then(m => m.loadFont(style, { weights: [w], subsets: ['latin'] }).waitUntilDone())
      .then(() => undefined)
    pending.set(key, p)
  }
  return p
}

const LOAD_TIMEOUT_MS = 15000

// Holds the frame until the given fonts are in. A font that fails or takes
// too long gives way to the fallback face rather than failing the render.
export function useCaptionFonts(fonts: { id: CaptionFontId; weight: number; italic: boolean }[]): void {
  const key = fonts.map(f => `${f.id}:${f.weight}:${f.italic}`).join('|')
  useEffect(() => {
    if (!key) return
    const handle = delayRender(`caption fonts ${key}`, { timeoutInMilliseconds: LOAD_TIMEOUT_MS + 5000 })
    let done = false
    const finish = () => {
      if (!done) {
        done = true
        continueRender(handle)
      }
    }
    const timer = setTimeout(finish, LOAD_TIMEOUT_MS)
    Promise.all(fonts.map(f => loadCaptionFont(f.id, f.weight, f.italic)))
      .catch(err => console.warn('caption font failed to load', err))
      .finally(() => {
        clearTimeout(timer)
        finish()
      })
    return () => {
      clearTimeout(timer)
      finish()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])
}
