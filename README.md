# Highlyte

Paste a YouTube podcast link, get back the meaningful moments as cut clips.
Handles episodes that mix English with Roman-script Hindi/Urdu.

## Architecture

- `backend/` — FastAPI app. Pipeline: yt-dlp ingest -> transcript (language
  check, VAD chunks, Whisper via Groq else local faster-whisper, then glossary
  and spelling fixes) -> LLM clip selection (needs `GROQ_KEY`; a job without
  it ends in "selection failed" with a Retry button) -> ffmpeg cuts.
  Job/clip metadata persisted to Supabase Postgres, and logins go through
  Supabase Auth (required, see below). Clip files stay on local disk under
  `data/clips/` unless R2 is configured.
- `frontend/` — Vue 3 + Vite SPA (Pinia store, Vue Router, axios). Polls job
  status and renders the highlight list.
- `supabase/migrations/` — the database schema as ordered migration files,
  applied with the Supabase CLI (see "Database migrations" below).

## Roman Urdu/Hindi transcription

Every job asks for the spoken language: **Hinglish** (default) or
**English**. Three short samples are checked with Whisper first; clear
English audio switches to English captions and clear Hindi/Urdu speech
switches to Hinglish, and the job page says so when that happens.

Transcription (`backend/pipeline/transcript.py`) normalises the audio,
splits it into chunks of at most two minutes at silences (Silero VAD
bundled with faster-whisper), and runs Whisper with `language="en"` on
each chunk: Groq when `GROQ_KEY` is set, local faster-whisper otherwise or
when Groq fails. Hinglish chunks get a Roman Urdu/Hindi seed prompt so
Whisper writes Roman letters instead of switching script or translating.
A glossary (`backend/pipeline/data/glossary.json`) and a house spelling
list (`spelling.json`) are then applied in code; both are plain JSON and
can grow without code changes. The transcript is stored in the
`transcripts` table.

Hindi mode plus transliteration was tested and rejected; see "Spike
results" in `docs/superpowers/specs/2026-09-25-hinglish-v1-roadmap.md`.

## Setup

### Non-technical teammates (Windows)
1. Get the `.env` file from whoever set up Supabase/AWS and put it in this
   folder (same place as `setup.bat`). It's shared once; it already has the
   team's Supabase and AWS Lambda credentials.
2. Double-click `setup.bat`. It installs Python/Node/ffmpeg if missing and
   sets everything up. Only needed once.
3. Double-click `start.bat` whenever you want to use HighLyte. It opens the
   app in your browser.
4. In the app, open the account menu -> Settings and paste your own free
   Groq key (get one at console.groq.com/keys). Each person uses their own.

Running the app locally like this, instead of through the shared server,
means your own internet connection downloads the videos — no "Tailscale not
connected" errors from a teammate's laptop being offline.

### Backend
```
cd HighLyte
python -m venv .venv
./.venv/Scripts/pip install -r requirements.txt   # Windows
# source .venv/bin/activate && pip install -r requirements.txt   # WSL/Linux
cp .env.example .env   # fill in SUPABASE_URL / SUPABASE_KEY
./.venv/Scripts/python -m uvicorn backend.main:app --reload --port 8000
```
`ffmpeg` must be on PATH (already present on this machine via winget).

### Frontend
```
cd frontend
npm install
npm run dev            # http://localhost:6100 (Vite proxies /api to the backend on :8000)
npm run build           # production build -> frontend/dist
```

The frontend calls the API on its own origin (`/api`), and Vite's dev and
preview servers proxy that to the backend. Keeping one origin is what lets
the backend's httpOnly login cookies travel with every request.

### Supabase (required)
1. Create a project at supabase.com.
2. Apply the migrations: `npx supabase db push --db-url "<connection string>"`
   (see "Database migrations" below for which connection string).
3. Put `SUPABASE_URL` and `SUPABASE_KEY` (the service-role key) in `.env` at
   the repo root.
Accounts live in Supabase Auth, so without these set login, signup and every
project endpoint answer 503 "Accounts need Supabase".

### Database migrations
Schema changes live in `supabase/migrations/` as timestamped SQL files.
Supabase records which ones a database has applied, so each file runs once
and nothing is ever re-run by hand.

- **Change the schema:** `npx supabase migration new <name>` creates an empty
  file; write only the change in it (`alter table jobs add column ...`).
  Never edit a migration that has already been applied.
- **Production:** the deploy workflow runs `supabase db push` before the new
  backend starts, on every push to master that touches
  `supabase/migrations/`. It needs the `SUPABASE_DB_URL` GitHub secret: the
  **Session pooler** connection string from the Supabase dashboard
  (Connect → Session pooler), with the database password filled in. The
  direct `db.<ref>.supabase.co` host is IPv6-only and GitHub runners can't
  reach it.
- **By hand:** `npx supabase db push --db-url "<same string>" --dry-run`
  lists what would be applied; drop `--dry-run` to apply.
- The first migration, `20260924000000_baseline.sql`, is the old
  `schema.sql`. Every statement in it is idempotent, so it applies safely to
  the existing production database.
- The deploy workflow always applies new migrations before the new backend
  starts (see "Production" above), so a caption-editing column like
  `words_original` is there before the code that reads it runs. Locally,
  apply migrations the same way before starting the backend:
  `npx supabase db push --db-url "$DBURL"` (caption editing needs the
  `words_original` column).

## Team accounts

Everyone logs in, and each project belongs to a team.

- **Sign up first after deploying.** The oldest team claims every project
  made before logins existed, and signup is open to anyone who can reach
  the app, so create your own team before sharing the URL.
- **Add teammates on the Team page** (admins only). HighLyte generates a
  password and shows it once; copy it and send it to the teammate yourself.
  It is never stored or shown again.
- **Behind https, set `COOKIE_SECURE=true`** in `.env` so the login cookies
  are only ever sent over https. Leave it unset for local http development,
  where secure cookies would not be sent at all.

## Vertical clips and rendering

Each highlight becomes a 9:16 short: the crop follows faces (or the
current speaker, or shows both people split-screen, or fits the whole
frame on a blurred background), with animated word-by-word captions and
an optional hook title. The clip page previews every change live in the
browser; the final mp4 is rendered with
[Remotion](https://www.remotion.dev) only when you export, either on this
machine (default) or on AWS Lambda.

### Rendering on this machine (no AWS)

`HIGHLYTE_RENDER_MODE=local` (or leaving the Lambda settings unset) renders
exports with `@remotion/renderer` and headless Chrome on your own CPU:

1. `cd renderer && npm install` (needs Node 18+ and ffmpeg on PATH).
2. `npm run render:test` renders the 8 s fixture and prints how long it
   took. The first run bundles the composition and downloads Chrome
   (about 150 MB, once); the second run shows the real speed.
3. Start the backend as usual. It warms the bundle and Chrome in the
   background (`HIGHLYTE_RENDER_PREPARE=0` turns that off).

Finished exports are kept in `data/renders/` and served from there (the same
download and zip buttons). Set `HIGHLYTE_RENDER_UPLOAD=1` to also copy them
to R2. Clip cutting, face analysis and yt-dlp always ran locally; only the
export used AWS. Tuning: `RENDER_MAX_ACTIVE` (exports at once, default 1),
`HIGHLYTE_RENDER_CONCURRENCY` (Chrome tabs per export, default: automatic),
`HIGHLYTE_NODE` (path to node). Set `HIGHLYTE_RENDER_MODE=lambda` to use
Lambda (below).

Layouts follow the camera: face analysis detects cuts (a jump in a tiny
grayscale thumbnail between samples) and tracks faces per shot. Split
shows the left person on top and the right person below only during
wide two-person shots; close-ups show one person full-frame. Clips made
before this change keep their old behaviour until the video is re-run.
After changing anything in `renderer/src`, re-run `npm run deploy:site`
so Lambda exports use the same layout as the preview.

The render cache key now includes the caption words, so the first export
of each existing clip after this change renders once more even if nothing
else about it changed.

- `renderer/` — the Remotion composition (layouts, caption presets, hook
  title). The same code runs in the browser preview and on Lambda.
  `npm run studio` opens Remotion Studio for designing presets;
  `npm run fixture:video && npm run stills` renders a still for every
  layout × preset.
- Remotion's free license covers teams of 3 or fewer people.
- Shape: each clip renders as 9:16, 4:5 or 1:1 (clip editor, "Shape"); the
  output size comes from the style through `calculateMetadata`.
- Brand kit: each member sets an accent colour, caption font (Montserrat,
  Poppins, Anton, Bebas Neue) and progress bar under Settings; their new
  clips start with it and any clip can still change it in its editor. It is
  stored in `team_members.brand_kit` (migration
  `20261123120000_member_brand_kit.sql`). After changing `renderer/`
  (fonts, progress bar, caption safe areas), redeploy the Lambda site
  (`npm run deploy:site` in `renderer/`): exports use the deployed bundle,
  so until then they ignore the font and progress bar and keep the old
  caption placement.

### One-time AWS setup

1. `cd renderer && npm install`
2. In the AWS console create an IAM user for HighLyte. Attach the policy
   printed by `npx remotion lambda policies user` to the user, and create
   the role described by `npx remotion lambda policies role` (role name
   `remotion-lambda-role`). Create an access key for the user.
3. Put the key, secret and region in `.env` (`REMOTION_AWS_*`), and also
   export them as `REMOTION_AWS_ACCESS_KEY_ID` / `REMOTION_AWS_SECRET_ACCESS_KEY`
   in the shell for the next two commands.
4. `npm run deploy:functions` — copy the function name into `REMOTION_FUNCTION_NAME`.
5. `npm run deploy:site` — copy the Serve URL into `REMOTION_SERVE_URL`.
   Re-run this whenever anything in `renderer/src` changes.
6. Create an AWS Budget alert at $5/month (Billing → Budgets).
7. Backstop cleanup: add a lifecycle rule on the `remotionlambda-*` S3
   bucket deleting objects under `renders/` after 1 day (HighLyte deletes
   each output after copying it to R2; this catches anything missed).
8. If renders fail with throttling errors, request a Lambda concurrency
   increase (Service Quotas → Lambda → Concurrent executions).

Remotion npm packages and the Python `remotion-lambda` client must be
the exact same version (currently 4.0.527). When upgrading, change both,
then redeploy the functions and the site; the backend logs a VERSION
MISMATCH line at startup if they differ.

### Tests
```
./.venv/Scripts/pip install -r requirements-dev.txt
./.venv/Scripts/python -m pytest              # fast suite
./.venv/Scripts/python -m pytest -m slow      # downloads the face model, runs MediaPipe
cd renderer && npm test
```

## Twitch and Kick

Paste a Twitch or Kick link on the New project page; the box shows the
platform and, for a VOD, its title and length. Working links:

| Link | Example |
|---|---|
| Twitch VOD | `twitch.tv/videos/123456789` (also `twitch.tv/<channel>/v/123…`) |
| Twitch clip | `clips.twitch.tv/<slug>`, `twitch.tv/<channel>/clip/<slug>` |
| Kick VOD | `kick.com/<channel>/videos/<uuid>`, `kick.com/video/<uuid>` |
| Kick clip | `kick.com/<channel>?clip=clip_…`, `kick.com/<channel>/clips/clip_…` |

Channel pages, video lists and streams that are live right now are
refused: use the VOD once the stream has ended (live recording is not
supported). A VOD can run for many hours, so Highlyte processes at most
`HIGHLYTE_MAX_SOURCE_S` seconds at a time (default 7200, two hours, which is
what the free Groq speech-to-text allowance covers in an hour). Pick a
"Part to clip" (From / To) for anything longer; only that part is downloaded,
transcribed and ranked, and each clip downloads just its own stretch of the
VOD. The export queue shows the source link, the part used and each clip's
time in the whole VOD. Kick needs browser impersonation, which comes from
`curl-cffi` (in `requirements.txt`): run `pip install -r requirements.txt`
after updating.

## Uploading a video

When YouTube blocks the download routes, or the video isn't on YouTube,
upload the file on the Home page instead (MP4, MOV, MKV, WebM or M4V, up
to 5 GB). The browser sends it straight to R2, so the bucket needs a CORS
rule and a lifecycle rule first: see
[docs/video-upload-setup.md](docs/video-upload-setup.md). For fewer YouTube
rate limits in the first place, see section 6 of
[docs/tailscale-download-route.md](docs/tailscale-download-route.md).

## Fixing a clip

The clip card offers fast edits without re-running the whole video.

- **Trim:** ±0.5 s nudges per edge, or step to the previous/next sentence.
  Reset to undo. Clips stay 8–60 s and cannot trim further than 8 s either
  side of the original cut.
- **Swap scene:** replaces the clip with a saved runner-up moment from clip
  selection. Uses no Groq tokens; runs in the background.
- **Regenerate:** re-ranks about 120 s either side of the clip with one small
  Groq call (needs `GROQ_KEY`). Runs in the background.
- **SRT:** download captions for the clip via `GET /api/clips/{id}/captions.srt`,
  and the renders zip includes `highlyte-<clipId>.srt` beside each mp4.

Both swap and regenerate run one at a time per video; a clip being replaced
cannot be edited or exported until it finishes. A swapped or regenerated clip
resets caption edits and trim. It keeps the caption preset, accent colour and
caption position; its layout and hook title come from the new moment. If the
action fails, the old clip is left exactly as it was.

Clips made before this change (spec v1) cannot be trimmed. Re-run the video
to make new v2 clips that support trimming.

Exports follow trims: the render cache key includes the bounds, so existing
cache entries miss once. After deploying `supabase/migrations/20260927120000_fix_in_place.sql`,
run `npm run deploy:site` in `renderer/` so Lambda exports can draw spec v2.

## How it works

1. **Ingest** — pull only the audio track via `yt-dlp`, cached by video ID.
   The video is never downloaded whole: each clip downloads just its own
   part (the clip plus 8 s either side) when it is prepared. Download
   proxies must be HTTP (`http://…`), because ffmpeg cannot use SOCKS.
2. **Transcript** — language check, VAD chunks, Whisper (Groq, else local
   faster-whisper), then glossary and spelling fixes in code.
3. **Clip selection** — an LLM (Groq, needs `GROQ_KEY`) picks candidate
   ranges from the transcript's thought units; cut points are then snapped
   in code, hard-rejected, scored and packed. Without `GROQ_KEY` the job
   ends in "selection failed" with a Retry button once one is set.
   `scripts/select_dry_run.py` runs this against a stored transcript and
   prints what it picks, without preparing clips.
4. **Cutting** — `ffmpeg -c copy` (fast path) or re-encode fallback.
5. **Frontend** — poll job status, render clip list with play/select/export.

## Open questions (carried over from original scope)

- [x] Output format: vertical 9:16 shorts (Phase 1)
- [x] Caption quality check before trusting auto-captions over Whisper (dropped: every job now uses Whisper)
- [x] LLM highlight scoring model choice (settled: Groq's `openai/gpt-oss-20b`,
      the old heuristic scorer retired — see clip-selection design)
