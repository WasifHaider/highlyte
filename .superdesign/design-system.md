# Highlyte design system (phase 6 redesign, logo palette)

## Product
Highlyte turns a long video (YouTube link or upload: podcasts, streams,
talks) into vertical 9:16 clips with animated Roman-script captions, for
Hinglish, Urdu + English and English speakers. Users are small content teams
and clippers posting to campaigns (Content Rewards, Vyro).

Jobs to be done:
1. New project: paste a link or upload, pick the language, what the video is
   (podcast / stream / talk) and an optional campaign, press Generate.
2. Watch progress (downloading → transcribing → analysing → preparing).
3. Review the clip board, open a clip in the full-screen editor, fix the
   moment (replace, trim) and the look (captions, layout, hook).
4. Queue the picks for export, clear the campaign checklist, render, download
   and copy the post text.
5. Find past projects (Projects); admins manage the team (Team).

## Information architecture
- **New** (`/`): the new-project form (link/upload, language, content type,
  campaign, clip length as grouped pill chips) and recent projects.
- **Project clip board** (`/jobs/:id`): video header, processing steps, the
  board of clip cards (poster, title, score, reason, first line; Edit,
  Replace moment, Undo, SRT), Style all, and the floating export pill.
- **Full-screen editor** (over the board, Esc or "Clips" closes it):
  - left: the transcript of the clip's spare video (click a word to jump,
    or to start/end the clip on it) and the caption / key-word editor;
  - centre: the 9:16 preview and the trim timeline (waveform, word-snapped
    handles, nudges, loops, undo/redo, warnings);
  - right: tabs Captions (grouped preset chips, font, position, accent),
    Layout (layout chips incl. Gameplay + facecam, shape, tighten, cutaways,
    zoom, progress bar), Hook (title, show, font, why this moment), Post
    (campaign checklist and post caption);
  - header: previous/next clip, Replace moment, Undo replace, save status.
- **Export queue** (drawer from the export pill): campaign preset,
  disclosure and hashtags, each selected clip with render status, its
  checklist (9:16, 15–60 s, hook in 2 s, captions on, 1080p, disclosure,
  caption, hashtags), download and "Copy post text"; Render, Download zip.
- Projects, Team, Settings, Log in, Sign up as before.

## Direction: dark, focused, a little loud
- Dark by default (the clips are the colour); a sun/moon toggle in the top
  bar switches to light and is remembered (`utils/theme.js`, localStorage
  `highlyte-theme`, applied before first paint in `index.html`).
- One accent, the logo teal, for primary actions, selected chips, the active tab,
  focus rings, the trim selection. Everything else is neutral.
- Choices are grouped pill chips, not dropdowns, when there are few options
  (content type, campaign, clip length, layout, caption presets).
- Content first: previews and the waveform are the hero; chrome recedes.
- Plain language labels, sentence case, no emoji.

## Colour tokens (`frontend/src/style.css`)
Every component uses tokens; no hard-coded light colours. The palette comes
from the logo (`frontend/public/logo-mark.svg`, `favicon.svg`): deep teal
**#004741** and cream **#F0EDE4**. Light uses the teal itself as the accent.
Dark uses lighter tints of the same hue (H 175 deg), because #004741 is too
dark to read on a dark surface; its neutrals are teal-tinted near-blacks and
the ink is the logo cream.

| token | dark (default) | light |
|---|---|---|
| `--bg` | #081110 | #FAF8F3 |
| `--bg-subtle` | #0D1918 | #F3F0E8 |
| `--surface` | #101E1D | #FFFFFF |
| `--surface-raised` (menus, pills, popovers) | #162726 | #FFFFFF |
| `--surface-2` | #1A2D2B | #ECE8DD |
| `--input-bg` | #0B1514 | #FFFFFF |
| `--border` / `--border-strong` | #213634 / #30504D | #E1DDD0 / #C5BFAE |
| `--ink` / `--ink-soft` / `--ink-faint` | #F0EDE4 / #B9BFB8 / #7F8D89 | #0F1F1D / #4A5B58 / #76837F |
| `--accent` / `--accent-hover` | #157971 / #0F6B64 | #004741 / #00332E |
| `--accent-soft` | rgba(45,185,170,.16) | rgba(0,71,65,.09) |
| `--accent-text` (accent on surfaces) | #75D7CB | #004741 |
| `--on-accent` | #FFFFFF | #F0EDE4 |
| `--logo` (the mark, via CSS mask `.brand-mark`) | #F0EDE4 | #004741 |
| `--danger`, `--warning`, `--success` | #F87171, #FBBF24, #66BB6A | #B42318, #B54708, #2F7D32 |
| `--veil` (busy overlay) | rgba(8,17,16,.55) | rgba(250,248,243,.55) |
| `--shadow-pop` | 0 12px 40px rgba(0,0,0,.5) | 0 12px 40px rgba(15,31,29,.14) |

Contrast (WCAG): light: ink on bg 16.0, ink-soft 6.8, accent-text 10.0,
on-accent on accent 9.1. Dark: ink on bg 16.3, ink-soft on surface 9.2,
accent-text on raised surface 9.1, white on accent 5.2, accent against the
surface 3.3 (UI component minimum 3).

## Typography
- 'Public Sans' (400/500/600); logo wordmark 'Sora' 600.
- Scale: page title 22/28 600 (hero 28); section title 15/22 600; body
  14/20; small/meta 12.5/18; column labels 11 600 uppercase, .06em.
- Times, scores and lengths use tabular figures.
- Caption presets render in their own Google fonts (renderer captions).

## Spacing, radius, layout
- 4px grid: 4, 8, 12, 16, 24, 32, 48.
- Radius: 8px inputs/buttons, 12px cards, 999px pills, chips and tabs.
- Page max width 1120px; clip board columns `minmax(440px, 1fr)`.
- Top bar 56px (`--topbar-h`); the editor's header is the same height.
- Editor columns: 340px | fluid | 380px (300 | fluid | 340 below 1280px);
  below 1024px it stacks preview → settings → transcript.

## Components
- Buttons: primary (accent fill), secondary (surface + border), ghost.
- Pill chip (`.pill`, `.pill-group`): 32px, border; selected = accent-soft
  fill, accent border, accent-text.
- Tabs (editor right column): segmented track, selected tab accent fill.
- Chips (`.chip`): neutral, `-accent`, `-warning`, `-success`, `-danger`.
- Cards: surface, 1px border, 12px radius; hover darkens the border.
- Drawer (export queue): right side under the top bar, surface, shadow-pop.
- Modal (Replace moment): centred, max 620px, backdrop rgba(0,0,0,.5).

## Motion
120–200ms ease-out for hover, toggles, drawers and the editor fade.
Respect `prefers-reduced-motion`.

## Constraints
- Keep the real logo mark (`/logo-mark.svg`) + "Highlyte" wordmark.
- Clip previews stay at their export shape (9:16 by default).
- Must work at 375px wide.
- Pinia stores and the API layer stay as they are; new UI reads them.
