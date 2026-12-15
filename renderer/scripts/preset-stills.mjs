// One still per caption preset (renderer/src/captions/presets.ts), plus a
// contact sheet, to review every style by eye after a change:
//   node scripts/preset-stills.mjs [presetId ...]
// Writes out/preset-stills/<id>.png, <id>-mid.png and sheet.html.
// Uses the fixture video (npm run fixture:video first).
import { bundle } from '@remotion/bundler'
import { renderStill, selectComposition } from '@remotion/renderer'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import path from 'node:path'

const spec = JSON.parse(readFileSync('src/__fixtures__/clip-spec.json', 'utf8'))
// v1 fixture: word times are clip-relative. A Hinglish line with marked
// (level 1) and key (level 2) words: the "NAHI / SAKTE" look.
const line = [['Ye', 0], ['hum', 0], ['NAHI', 1], ['kar', 0], ['SAKTE', 2], ['bhai', 0], ['seriously', 0], ['never', 2]]
spec.words = line.map(([text, emphasis], i) => ({ text, start: 0.2 + i * 0.32, end: 0.2 + i * 0.32 + 0.28, emphasis }))
spec.hookTitle = null

const src = readFileSync('src/captions/presets.ts', 'utf8')
const all = [...src.matchAll(/id: '([a-z0-9-]+)', label: '([^']+)', group: '(\w+)'(, hidden: true)?/g)]
  .filter(m => !m[4]).map(m => ({ id: m[1], label: m[2], group: m[3] }))
const want = process.argv.slice(2)
const presets = want.length ? all.filter(p => want.includes(p.id)) : all
const out = 'out/preset-stills'
mkdirSync(out, { recursive: true })

const serveUrl = await bundle({ entryPoint: path.resolve('src/index.ts') })
for (const p of presets) {
  const inputProps = {
    spec,
    style: { layout: 'fit', captionPreset: p.id, showHook: false, hookTitle: null, accent: '#FFD400', captionPosition: 'lower' },
  }
  const composition = await selectComposition({ serveUrl, id: 'Clip', inputProps })
  // Frame 60 (2.0 s): a settled page; frame 50: mid-entrance on
  // word-reveal styles.
  for (const [suffix, frame] of [['', 60], ['-mid', 50]]) {
    await renderStill({ composition, serveUrl, output: `${out}/${p.id}${suffix}.png`, inputProps, frame, scale: 0.5 })
  }
  console.log('rendered', p.id)
}
const cells = all.map(p => `<figure><img src="${p.id}.png"><img src="${p.id}-mid.png"><figcaption>${p.group} · ${p.label}</figcaption></figure>`).join('\n')
writeFileSync(`${out}/sheet.html`, `<style>body{background:#111;color:#ddd;font:14px sans-serif;display:flex;flex-wrap:wrap;gap:12px}figure{margin:0}img{width:180px}</style>${cells}`)
