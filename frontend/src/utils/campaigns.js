// Campaign presets: the posting rules of clipping programs. Mirrors
// backend/campaigns.py (tests/test_campaigns.py checks the two agree).

const BASE = { aspect: '9:16', minS: 15, maxS: 60, hookS: 2, captions: true, height: 1920 }

export const CAMPAIGNS = {
  'content-rewards': { ...BASE, label: 'Content Rewards' },
  'vyro': { ...BASE, label: 'Vyro' },
}

export const CAMPAIGN_OPTIONS = [
  { value: 'none', label: 'No campaign', hint: 'Just clips' },
  { value: 'content-rewards', label: 'Content Rewards', hint: '9:16 · 15–60 s · hook in 2 s' },
  { value: 'vyro', label: 'Vyro', hint: '9:16 · 15–60 s · hook in 2 s' },
]

export const emptyCampaign = () => ({ preset: 'none', disclosure: '', hashtags: '', captions: {} })

// One clip's checklist for the export queue. `render` is the clip's 9:16
// render (or undefined). Each item: { id, label, ok, detail }.
export function campaignChecklist(clip, campaign, render) {
  const rules = CAMPAIGNS[campaign?.preset]
  if (!rules || !clip?.spec) return []
  const spec = clip.spec
  const style = clip.style || {}
  const length = spec.end - spec.start
  const first = (spec.words || []).find(w => w.end > spec.start && w.start < spec.end)
  const speechAt = first ? Math.max(0, first.start - spec.start) : null
  const hookShown = !!(style.showHook && style.hookTitle)
  const aspect = style.aspect || '9:16'
  const post = campaign.captions?.[clip.id] || ''
  return [
    { id: 'aspect', label: 'Vertical 9:16', ok: aspect === rules.aspect, detail: aspect === rules.aspect ? '' : `Set to ${aspect}` },
    {
      id: 'length', label: `${rules.minS}–${rules.maxS} s long`, ok: length >= rules.minS - 1e-3 && length <= rules.maxS + 1e-3,
      detail: `${length.toFixed(1)} s`,
    },
    {
      id: 'hook', label: `Hook in the first ${rules.hookS} s`,
      ok: speechAt !== null && (speechAt <= rules.hookS || hookShown),
      detail: speechAt === null ? 'No speech found' : `Speech at ${speechAt.toFixed(1)} s${hookShown ? ' · hook title on' : ''}`,
    },
    { id: 'captions', label: 'Captions on', ok: (spec.words || []).length > 0, detail: '' },
    { id: 'hd', label: '1080p export', ok: aspect === '9:16', detail: render?.status === 'done' ? 'Rendered 1080×1920' : 'Renders at 1080×1920' },
    { id: 'disclosure', label: 'Disclosure', ok: !!campaign.disclosure.trim(), detail: '' },
    { id: 'caption', label: 'Post caption', ok: !!post.trim(), detail: '' },
    { id: 'hashtags', label: 'Hashtags', ok: !!campaign.hashtags.trim(), detail: '' },
  ]
}

// The full text to paste with the post: caption, hashtags, disclosure.
export function postText(clip, campaign) {
  return [campaign.captions?.[clip.id], campaign.hashtags, campaign.disclosure]
    .map(s => (s || '').trim()).filter(Boolean).join('\n\n')
}
