// Renders one clip to an mp4 on this machine with @remotion/renderer: the
// local counterpart of the Lambda render. The backend (backend/render.py,
// LocalRenderer) starts it as a child process, one per export:
//
//   node scripts/render-local.mjs --props props.json --out out.mp4 \
//        --progress progress.json [--source <file>] [--concurrency N]
//   node scripts/render-local.mjs --prepare      (bundle + Chrome only)
//
// props.json is the composition's input props ({spec, style}), as Lambda gets
// them. spec.source.url may be a web link (downloaded first), or pass --source
// a local file; either way the page reads the video from a tiny server on
// 127.0.0.1. The Remotion bundle is built once and cached in renderer/.bundle
// (rebuilt when anything under src/ or package.json changes); Chrome Headless
// Shell is downloaded by Remotion on the first run.
//
// A ranking video (--composition Ranking) has several clips: props.entries[i]
// .spec.source.url is "local:<file>" or a web link, and each is served (or
// downloaded first) the same way.
//
// progress.json is rewritten about once a second:
//   {state: preparing|rendering|done|error, progress: 0..1, message, pid, updatedAt}
import { createHash } from 'node:crypto'
import { createReadStream, createWriteStream, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { dirname, join, resolve } from 'node:path'
import { pipeline } from 'node:stream/promises'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const BUNDLE_DIR = process.env.HIGHLYTE_BUNDLE_DIR || join(ROOT, '.bundle')

const args = {}
for (let i = 2; i < process.argv.length; i++) {
  const a = process.argv[i]
  if (!a.startsWith('--')) continue
  const key = a.slice(2)
  const next = process.argv[i + 1]
  if (next === undefined || next.startsWith('--')) args[key] = true
  else { args[key] = next; i++ }
}

let status = { state: 'preparing', progress: 0, message: 'starting', pid: process.pid, updatedAt: Date.now() }
function report(patch = {}) {
  status = { ...status, ...patch, updatedAt: Date.now() }
  if (typeof args.progress !== 'string') return
  try { writeFileSync(args.progress, JSON.stringify(status)) } catch { /* the reader retries */ }
}
const heartbeat = setInterval(() => report(), 1000)
heartbeat.unref()

function fail(e) {
  // Chrome closing its tabs after the last frame can reject late; the clip is already written.
  if (status.state === 'done') process.exit(0)
  const message = String(e?.stack || e?.message || e).slice(0, 4000)
  console.error(message)
  report({ state: 'error', message })
  clearInterval(heartbeat)
  process.exit(1)
}
process.on('uncaughtException', fail)
process.on('unhandledRejection', fail)

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

function sourceFingerprint() {
  const h = createHash('sha1')
  const walk = (dir) => {
    for (const name of readdirSync(dir).sort()) {
      const p = join(dir, name)
      const st = statSync(p)
      if (st.isDirectory()) walk(p)
      else if (!name.endsWith('.test.ts')) h.update(`${p.slice(ROOT.length)}:${st.size}:${Math.floor(st.mtimeMs)}\n`)
    }
  }
  walk(join(ROOT, 'src'))
  h.update(readFileSync(join(ROOT, 'package.json')))
  return h.digest('hex').slice(0, 16)
}

/** The bundle's folder, built if it is missing or out of date. Renders that
 * start together wait for the one that is building it. */
async function ensureBundle() {
  const key = sourceFingerprint()
  const dir = join(BUNDLE_DIR, key)
  const ready = join(dir, 'index.html')
  if (existsSync(ready)) return dir
  mkdirSync(BUNDLE_DIR, { recursive: true })
  const lock = join(BUNDLE_DIR, `${key}.lock`)
  for (let waited = 0; ; waited += 500) {
    try {
      mkdirSync(lock)
      break
    } catch {
      if (existsSync(ready)) return dir
      // A lock older than 10 minutes belongs to a crashed build.
      try { if (Date.now() - statSync(lock).mtimeMs > 600000) rmSync(lock, { recursive: true, force: true }) } catch { /* gone */ }
      if (waited > 660000) throw new Error('timed out waiting for another render to build the bundle')
      report({ message: 'waiting for the bundle to be built' })
      await sleep(500)
    }
  }
  try {
    if (existsSync(ready)) return dir
    report({ message: 'bundling the composition (first run only)' })
    const { bundle } = await import('@remotion/bundler')
    const tmp = `${dir}.tmp`
    rmSync(tmp, { recursive: true, force: true })
    // publicDir: null keeps renderer/public (the multi-MB fixture video) out of it.
    await bundle({ entryPoint: join(ROOT, 'src', 'index.ts'), outDir: tmp, publicDir: null })
    rmSync(dir, { recursive: true, force: true })
    const { renameSync } = await import('node:fs')
    renameSync(tmp, dir)
    // Older bundles are not needed any more.
    for (const name of readdirSync(BUNDLE_DIR)) {
      if (name !== key && !name.endsWith('.lock')) rmSync(join(BUNDLE_DIR, name), { recursive: true, force: true })
    }
  } finally {
    rmSync(lock, { recursive: true, force: true })
  }
  return dir
}

async function ensureChrome() {
  const { ensureBrowser } = await import('@remotion/renderer')
  report({ message: 'checking Chrome (downloaded on the first run)' })
  await ensureBrowser({
    onBrowserDownload: () => ({
      version: null,
      onProgress: ({ percent }) => report({ message: `downloading Chrome ${Math.round((percent || 0) * 100)}%` }),
    }),
  })
}

async function download(url, to) {
  const res = await fetch(url)
  if (!res.ok || !res.body) throw new Error(`could not download the clip (${res.status})`)
  await pipeline(res.body, createWriteStream(to))
}

/** Serves files with Range support (the video decoder seeks): paths[i] at
 * /s/<i>.mp4, and the first one at any other path (/source.mp4). */
function serveFiles(paths) {
  const server = createServer((req, res) => {
    const m = /^\/s\/(\d+)\.mp4/.exec(req.url || '')
    const path = paths[m ? Number(m[1]) : 0]
    if (!path) { res.writeHead(404); res.end(); return }
    const size = statSync(path).size
    const range = /^bytes=(\d*)-(\d*)$/.exec(req.headers.range || '')
    let start = 0
    let end = size - 1
    if (range && (range[1] || range[2])) {
      if (range[1]) { start = Number(range[1]); if (range[2]) end = Math.min(end, Number(range[2])) }
      else { start = Math.max(0, size - Number(range[2])) }
    }
    if (start > end || start >= size) { res.writeHead(416, { 'Content-Range': `bytes */${size}` }); res.end(); return }
    res.writeHead(range ? 206 : 200, {
      'Content-Type': 'video/mp4', 'Accept-Ranges': 'bytes', 'Content-Length': end - start + 1,
      'Access-Control-Allow-Origin': '*',
      ...(range ? { 'Content-Range': `bytes ${start}-${end}/${size}` } : {}),
    })
    if (req.method === 'HEAD') { res.end(); return }
    createReadStream(path, { start, end }).pipe(res)
  })
  return new Promise((ok) => server.listen(0, '127.0.0.1', () => ok({ server, port: server.address().port })))
}

const serveFile = (path) => serveFiles([path])

/** A local file for a clip source: "local:<file>", or a link downloaded to the path "to". */
async function localSource(url, to, what) {
  if (typeof url === 'string' && url.startsWith('local:')) return resolve(url.slice('local:'.length))
  if (!/^https?:/.test(url || '')) throw new Error(what + ' has no source file or link')
  report({ message: 'downloading ' + what })
  await download(url, to)
  return to
}

async function main() {
  if (args.prepare) {
    await ensureChrome()
    await ensureBundle()
    report({ state: 'done', progress: 1, message: 'ready' })
    return
  }
  if (typeof args.props !== 'string' || typeof args.out !== 'string') throw new Error('--props and --out are required')
  const props = JSON.parse(readFileSync(args.props, 'utf8'))
  const workDir = dirname(resolve(args.out))
  mkdirSync(workDir, { recursive: true })

  await ensureChrome()
  const serveUrl = await ensureBundle()
  const compositionId = typeof args.composition === 'string' ? args.composition : 'Clip'

  if (compositionId !== 'Clip') {
    const entries = props.entries || []
    const paths = []
    for (let i = 0; i < entries.length; i++) {
      const p = await localSource(entries[i].spec?.source?.url, join(workDir, 'source-' + i + '.mp4'), 'entry #' + entries[i].rank)
      if (!existsSync(p)) throw new Error('clip file not found: ' + p)
      paths.push(p)
    }
    const { server, port } = await serveFiles(paths)
    entries.forEach((e, i) => { e.spec.source.url = 'http://127.0.0.1:' + port + '/s/' + i + '.mp4' })
    try {
      await renderComposition(serveUrl, compositionId, props)
    } finally {
      server.close()
    }
    report({ state: 'done', progress: 1, message: 'done' })
    return
  }

  // The clip: a local file (--source) or a link to download, then served locally.
  let sourcePath = typeof args.source === 'string' ? resolve(args.source) : null
  if (!sourcePath) {
    const url = props.spec?.source?.url
    if (!/^https?:/.test(url || '')) throw new Error('the clip has no source file or link')
    sourcePath = join(workDir, 'source.mp4')
    report({ message: 'downloading the clip' })
    await download(url, sourcePath)
  }
  if (!existsSync(sourcePath)) throw new Error(`clip file not found: ${sourcePath}`)
  const { server, port } = await serveFile(sourcePath)
  props.spec.source.url = `http://127.0.0.1:${port}/source.mp4`

  try {
    await renderComposition(serveUrl, 'Clip', props)
  } finally {
    server.close()
  }
  report({ state: 'done', progress: 1, message: 'done' })
}

async function renderComposition(serveUrl, id, props) {
  const { renderMedia, selectComposition } = await import('@remotion/renderer')
  report({ message: 'preparing the composition' })
  const composition = await selectComposition({ serveUrl, id, inputProps: props })
  report({ state: 'rendering', message: 'rendering', progress: 0 })
  let last = 0
  await renderMedia({
    composition,
    serveUrl,
    codec: 'h264',
    crf: 20,
    imageFormat: 'jpeg',
    outputLocation: resolve(args.out),
    inputProps: props,
    overwrite: true,
    ...(args.concurrency ? { concurrency: Number(args.concurrency) } : {}),
    onProgress: ({ progress }) => {
      if (progress - last >= 0.005 || progress >= 1) { last = progress; report({ progress }) }
    },
  })
}

main().then(() => { clearInterval(heartbeat); process.exit(0) }, fail)
