// Which site a pasted link is from, and the time range of a long VOD.
// Mirrors backend/pipeline/sources.py (tests/test_sources.py runs both
// against the same cases in tests/source_cases.json); the server has the
// last word.

export const PLATFORMS = {
  youtube: { label: 'YouTube', short: 'YT' },
  twitch: { label: 'Twitch', short: 'TW' },
  kick: { label: 'Kick', short: 'K' },
  upload: { label: 'Upload', short: 'UP' },
  other: { label: 'Link', short: '' },
}

const CHANNEL = "That's a channel link. Paste the link of a VOD or a clip. If the streamer is live right now, use the VOD once the stream has ended (live recording isn't supported yet)."
const LIST = 'That\'s a list of videos. Open one VOD or clip and paste its link.'

const TWITCH_HOSTS = ['twitch.tv', 'www.twitch.tv', 'm.twitch.tv', 'go.twitch.tv', 'clips.twitch.tv', 'player.twitch.tv']
const KICK_HOSTS = ['kick.com', 'www.kick.com']
const YOUTUBE_HOSTS = ['youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com', 'youtu.be', 'www.youtu.be']
const KICK_RESERVED = ['video', 'videos', 'categories', 'category', 'search', 'auth', 'browse', 'clips', 'following', 'dashboard']
const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i
const SLUG = /^[A-Za-z0-9_-]+$/
const TWITCH_LISTS = ['videos', 'clips', 'schedule', 'about', 'videos/all', 'collections', 'followers', 'directory']

function twitch(u, host) {
  const path = u.pathname.replace(/^\/+|\/+$/g, '')
  const q = u.searchParams
  if (host === 'player.twitch.tv') {
    const v = (q.get('video') || '').match(/^v?(\d+)$/)
    if (v) return { platform: 'twitch', kind: 'vod' }
    if (SLUG.test(q.get('clip') || '')) return { platform: 'twitch', kind: 'clip' }
    return { platform: 'twitch', kind: null, error: 'That Twitch player link has no video in it' }
  }
  if (host === 'clips.twitch.tv') {
    const slug = path === 'embed' ? q.get('clip') || '' : path
    if (SLUG.test(slug)) return { platform: 'twitch', kind: 'clip' }
    return { platform: 'twitch', kind: null, error: 'That Twitch clip link is incomplete' }
  }
  if (/^(?:[^/]+\/)?v(?:ideo)?\/\d+$/.test(path) || /^videos\/\d+$/.test(path)) return { platform: 'twitch', kind: 'vod' }
  if (/^(?:[^/]+\/)?clip\/[A-Za-z0-9_-]+$/.test(path)) return { platform: 'twitch', kind: 'clip' }
  if (!path) return { platform: 'twitch', kind: null, error: 'Paste the link of a Twitch VOD or clip' }
  const parts = path.split('/')
  if (parts.length === 1) return { platform: 'twitch', kind: null, error: CHANNEL }
  if (TWITCH_LISTS.includes(parts.slice(1).join('/')) || TWITCH_LISTS.includes(parts[1]) || TWITCH_LISTS.includes(parts[0])) {
    return { platform: 'twitch', kind: null, error: LIST }
  }
  return { platform: 'twitch', kind: null, error: "That Twitch link isn't a VOD or a clip. VOD links look like twitch.tv/videos/123456789." }
}

function kick(u) {
  const parts = u.pathname.split('/').filter(Boolean)
  const clipQ = u.searchParams.get('clip') || ''
  if (parts.length === 2 && parts[0] === 'video' && UUID.test(parts[1])) return { platform: 'kick', kind: 'vod' }
  if (parts.length === 3 && parts[1] === 'videos' && UUID.test(parts[2])) return { platform: 'kick', kind: 'vod' }
  if (parts.length === 1 && clipQ.startsWith('clip_') && SLUG.test(clipQ)) return { platform: 'kick', kind: 'clip' }
  if (parts.length === 3 && parts[1] === 'clips' && parts[2].startsWith('clip_') && SLUG.test(parts[2])) return { platform: 'kick', kind: 'clip' }
  if (!parts.length) return { platform: 'kick', kind: null, error: 'Paste the link of a Kick VOD or clip' }
  if (parts.length === 1 && !KICK_RESERVED.includes(parts[0])) return { platform: 'kick', kind: null, error: CHANNEL }
  if ((parts.length === 2 && ['videos', 'clips'].includes(parts[1])) || ['videos', 'clips'].includes(parts[0])) {
    return { platform: 'kick', kind: null, error: LIST }
  }
  return { platform: 'kick', kind: null, error: "That Kick link isn't a VOD or a clip. VOD links look like kick.com/channel/videos/…" }
}

/** {platform, kind, error?} for what is typed in the link box, or null while
 * it isn't a link yet. `error` is set for Twitch / Kick links that can't be
 * processed (a channel, a list); the server rejects them too. */
export function detectSource(text) {
  let raw = (text || '').trim()
  if (!raw) return null
  if (raw.toLowerCase().startsWith('upload:')) return { platform: 'upload', kind: 'upload' }
  if (!raw.includes('://')) raw = 'https://' + raw
  let u
  try { u = new URL(raw) } catch { return null }
  if (!/^https?:$/.test(u.protocol) || !u.hostname.includes('.')) return null
  const host = u.hostname.toLowerCase()
  if (TWITCH_HOSTS.includes(host)) return twitch(u, host)
  if (KICK_HOSTS.includes(host)) return kick(u)
  if (YOUTUBE_HOSTS.includes(host)) return { platform: 'youtube', kind: 'video' }
  return { platform: 'other', kind: 'other' }
}

/** Seconds from "1:23:45", "23:45", "90", "1h2m3s" (or '' / null for none). */
export function parseClock(text) {
  const t = String(text ?? '').trim().toLowerCase()
  if (!t) return null
  const hms = t.match(/^(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+(?:\.\d+)?)s?)?$/)
  if (/[hms]/.test(t) && hms) return (+hms[1] || 0) * 3600 + (+hms[2] || 0) * 60 + (+hms[3] || 0)
  if (/^\d+(?::\d{1,2}){0,2}(?:\.\d+)?$/.test(t)) {
    return t.split(':').reduce((acc, p) => acc * 60 + parseFloat(p), 0)
  }
  return NaN
}

export function formatClock(seconds) {
  const s = Math.max(0, Math.round(seconds || 0))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  const mm = String(m).padStart(2, '0')
  const ss = String(sec).padStart(2, '0')
  return h ? `${h}:${mm}:${ss}` : `${m}:${ss}`
}

/** Why a typed range can't be used, or '' when it is fine. Start / end are
 * the raw text of the two fields; `maxS` the server's limit (null: unknown),
 * `durationS` the video's length (null: unknown). */
export function rangeProblem(startText, endText, maxS, durationS) {
  const start = parseClock(startText)
  const end = parseClock(endText)
  if (Number.isNaN(start) || Number.isNaN(end)) return 'Use a time like 1:30:00 or 90:00'
  if (start === null && end === null) return ''
  const s = start ?? 0
  const e = end ?? (maxS ? s + maxS : null)
  if (e !== null && e <= s) return 'The end has to be after the start'
  if (e !== null && e - s < 30) return 'Pick at least 30 seconds'
  if (maxS && e !== null && e - s > maxS + 0.5) return `Pick at most ${formatClock(maxS)} at a time`
  if (durationS && s >= durationS - 30) return `The video is only ${formatClock(durationS)} long`
  return ''
}
