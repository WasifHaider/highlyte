// Renders the fixture clip (8 s, 1080x1920) on this machine and prints how long
// it took: `npm run render:test`. Run it twice: the first run builds the
// bundle and downloads Chrome, the second shows the real render speed.
import { execFileSync, spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { cpus, totalmem } from 'node:os'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const video = join(ROOT, 'public', 'fixture.mp4')
if (!existsSync(video)) execFileSync(process.execPath, [join(ROOT, 'scripts', 'make-fixture-video.mjs')], { cwd: ROOT, stdio: 'inherit' })

const spec = JSON.parse(readFileSync(join(ROOT, 'src', '__fixtures__', 'clip-spec-v2.json'), 'utf8'))
const style = { layout: spec.reframe.auto, captionPreset: 'bold-pop', showHook: true, hookTitle: spec.hookTitle, accent: '#FFD400', captionPosition: 'lower' }
const out = join(ROOT, 'out', 'local-test')
mkdirSync(out, { recursive: true })
writeFileSync(join(out, 'props.json'), JSON.stringify({ spec, style }))

const seconds = spec.end - spec.start
console.log(`${cpus()[0].model.trim()}, ${cpus().length} threads, ${(totalmem() / 1024 ** 3).toFixed(0)} GB RAM`)
const t0 = Date.now()
const r = spawnSync(process.execPath, [
  join(ROOT, 'scripts', 'render-local.mjs'), '--props', join(out, 'props.json'), '--out', join(out, 'clip.mp4'),
  '--progress', join(out, 'progress.json'), '--source', video,
], { cwd: ROOT, stdio: 'inherit' })
if (r.status !== 0) process.exit(r.status || 1)
const took = (Date.now() - t0) / 1000
console.log(`rendered ${seconds} s of video (${Math.round(seconds * 30)} frames) in ${took.toFixed(1)} s: ` +
  `${(took / seconds).toFixed(1)} s of render per second of clip -> ${join('out', 'local-test', 'clip.mp4')}`)
