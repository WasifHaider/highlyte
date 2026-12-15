import { useMemo } from 'react'
import { AbsoluteFill, useCurrentFrame, useVideoConfig } from 'remotion'
import { Captions } from './captions/Captions'
import { HookTitle } from './HookTitle'
import { LayoutView } from './layouts/LayoutView'
import { ProgressBar } from './ProgressBar'
import { captionPositionAt, resolveView } from './lib/view'
import { FACECAM_SHARE } from './lib/frame'
import { toClipTime } from './lib/timeline'
import { onFrameGrid } from './lib/shots'
import { buildTimeline, outputWords, toSource } from './lib/tighten'
import type { ClipProps } from './schema'

export const ClipComposition: React.FC<ClipProps> = ({ spec, style, posterUrl, shotsUrl }) => {
  const clip = useMemo(() => toClipTime(spec), [spec])
  // Tightening cuts dead air: the clip plays as kept pieces of the source,
  // and captions and zoom run on the shorter output timeline.
  const timeline = useMemo(() => buildTimeline(clip, style.tighten), [clip, style.tighten])
  const words = useMemo(() => outputWords(timeline, clip.words), [timeline, clip.words])
  const frame = useCurrentFrame()
  const { fps, height } = useVideoConfig()
  const tSource = onFrameGrid(timeline.tightened ? toSource(timeline, frame / fps) : frame / fps, clip.start, fps, clip.source.fps)
  const position = captionPositionAt(clip, style, tSource, fps)
  // Gameplay layout: the hook sits on the seam between facecam and game.
  const hookY = style.layout === 'gameplay' && resolveView(clip, 'gameplay', tSource).kind === 'one'
    ? Math.round(height * FACECAM_SHARE) : undefined
  return (
    <AbsoluteFill style={{ backgroundColor: 'black' }}>
      <LayoutView spec={clip} layout={style.layout} aspect={style.aspect} zoom={style.zoom} posterUrl={posterUrl}
        shotsUrl={shotsUrl} cutaway={style.cutaway}
        timeline={timeline} words={words} />
      <Captions words={words} preset={style.captionPreset} accent={style.accent} position={position} font={style.font}
        captionFont={style.captionFont} aspect={style.aspect} />
      {style.showHook && style.hookTitle ? <HookTitle text={style.hookTitle} font={style.font} aspect={style.aspect} centerY={hookY} /> : null}
      {style.progressBar === 'top' || style.progressBar === 'bottom'
        ? <ProgressBar edge={style.progressBar} color={style.accent} />
        : null}
    </AbsoluteFill>
  )
}
