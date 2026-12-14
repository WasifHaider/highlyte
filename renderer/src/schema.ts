// Mirrors backend/spec.py. The Python-generated fixture in __fixtures__ is
// parsed by schema.test.ts, so a change on one side that the other side
// doesn't know about fails a test instead of a render.
// Spec v2 stores times from file start; v1 from clip start (see lib/timeline.ts).
import { z } from 'zod'
import { CAPTION_PRESET_IDS } from './captions/presets'

export const layoutSchema = z.enum(['follow', 'speaker', 'split', 'fit', 'gameplay'])

export const wordSchema = z.object({
  text: z.string(),
  start: z.number(),
  end: z.number(),
  // 0 none, 1 marked, 2 key word (captions/anim.ts emphasisLevel); specs
  // from before levels store a boolean, true meaning 1.
  emphasis: z.union([z.boolean(), z.literal(0), z.literal(1), z.literal(2)]).optional(),
})

export const trackPointSchema = z.object({
  t: z.number(),
  cx: z.number(),
  cy: z.number(),
  w: z.number(),
  h: z.number(),
})

export const shotSchema = z.object({
  start: z.number(),
  end: z.number(),
  kind: z.enum(['two', 'one', 'none']),
  faceIds: z.array(z.number().int()),
  // Index into the clip's shot-poster strip (preview only, see LayoutView).
  poster: z.number().int().nullable().optional(),
})

export const clipSpecSchema = z.object({
  version: z.union([z.literal(1), z.literal(2)]),
  clipId: z.string(),
  source: z.object({
    url: z.string(),
    width: z.number().int().positive(),
    height: z.number().int().positive(),
    fps: z.number().positive(),
    duration: z.number().positive().nullable().optional(),
  }),
  start: z.number().min(0),
  end: z.number(),
  words: z.array(wordSchema),
  wordsApprox: z.boolean(),
  hookTitle: z.string().nullable(),
  viralityScore: z.number().min(0).max(10),
  reframe: z.object({
    auto: layoutSchema,
    faces: z.array(z.object({ id: z.number().int(), track: z.array(trackPointSchema) })),
    speakerTimeline: z.array(z.object({ t: z.number(), faceId: z.number().int() })),
    shots: z.array(shotSchema).default([]),
    // Shots start exactly on frame-accurate cuts (backend cutdetect.py).
    cutsExact: z.boolean().default(false),
    posters: z.number().int().min(0).default(0),
  }),
  // Pauses in the speech, [start, end] in the same time base as the words
  // (lib/tighten.ts). Missing on clips prepared before they were measured.
  silences: z.array(z.tuple([z.number(), z.number()])).default([]),
  // Audio level of the cut file, 20 a second, 0-100 (trim editor waveform).
  peaks: z.array(z.number()).default([]),
})

export const clipStyleSchema = z.object({
  layout: layoutSchema,
  // Ids from captions/presets.ts (backend CaptionPreset mirrors them).
  captionPreset: z.enum(CAPTION_PRESET_IDS as [string, ...string[]]),
  showHook: z.boolean(),
  hookTitle: z.string().max(80).nullable(),
  accent: z.string().regex(/^#[0-9A-Fa-f]{6}$/),
  captionPosition: z.enum(['lower', 'middle']),
  // Added later: styles saved before them parse to these defaults, and raw
  // props without them render the same (fonts.fontFor, ProgressBar).
  font: z.enum(['montserrat', 'poppins', 'anton', 'bebas']).default('montserrat'),
  progressBar: z.enum(['off', 'top', 'bottom']).default('off'),
  aspect: z.enum(['9:16', '4:5', '1:1']).default('9:16'),
  zoom: z.enum(['off', 'emphasis', 'dynamic']).default('off'),
  tighten: z.enum(['off', 'pauses', 'all']).default('off'),
  // What a cutaway (a shot with no usable face: B-roll, a screen) shows:
  // fit = whole picture over a blurred copy, fill = its middle filling the
  // frame, hold = the previous shot's framing kept (lib/view.ts).
  cutaway: z.enum(['fit', 'fill', 'hold']).default('fit'),
  // Caption font: the preset's own ('preset') or a brand font over it.
  captionFont: z.enum(['preset', 'montserrat', 'poppins', 'anton', 'bebas']).default('preset'),
})

// posterUrl and shotsUrl are preview-only (the fit background in the browser
// Player, see layouts/LayoutView.tsx); renders never receive them.
export const clipPropsSchema = z.object({
  spec: clipSpecSchema, style: clipStyleSchema, posterUrl: z.string().optional(), shotsUrl: z.string().optional(),
})

// A ranking video ("Top 5 Oops Moments", RankingComposition.tsx): the
// entries in countdown order (#N first), each a clip's spec and style as it
// plays inside the video. Mirrors backend main.py _build_ranking_props_with.
export const rankingAspectSchema = z.enum(['9:16', '16:9'])
export const rankingEntrySchema = z.object({
  rank: z.number().int().min(1).max(20),
  label: z.string().max(80).default(''),
  spec: clipSpecSchema,
  // The clip's style; inside a 16:9 ranking video its aspect is 16:9.
  style: clipStyleSchema.extend({ aspect: z.enum(['9:16', '4:5', '1:1', '16:9']).default('9:16') }),
  posterUrl: z.string().optional(),
  shotsUrl: z.string().optional(),
})
export const rankingPropsSchema = z.object({
  title: z.string().max(100).default(''),
  aspect: rankingAspectSchema.default('9:16'),
  showIntro: z.boolean().default(true),
  showOutro: z.boolean().default(false),
  outroText: z.string().max(100).default(''),
  showLabels: z.boolean().default(true),
  accent: z.string().regex(/^#[0-9A-Fa-f]{6}$/).default('#FFD400'),
  entries: z.array(rankingEntrySchema).min(1).max(10),
})

export type Layout = z.infer<typeof layoutSchema>
export type Word = z.infer<typeof wordSchema>
export type TrackPoint = z.infer<typeof trackPointSchema>
export type Shot = z.infer<typeof shotSchema>
export type ClipSpec = z.infer<typeof clipSpecSchema>
export type ClipStyle = z.infer<typeof clipStyleSchema>
export type Cutaway = ClipStyle['cutaway']
export type ClipProps = z.infer<typeof clipPropsSchema>
export type RankingEntry = z.infer<typeof rankingEntrySchema>
export type RankingProps = z.infer<typeof rankingPropsSchema>
