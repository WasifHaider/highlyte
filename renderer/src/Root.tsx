import { Composition } from 'remotion'
import { ClipComposition } from './ClipComposition'
import { RankingComposition } from './RankingComposition'
import { FPS, OUT_H, OUT_W, durationInFrames, sizeFor } from './constants'
import { clipFrames } from './lib/tighten'
import { rankingTimeline } from './lib/ranking'
import fixture from './__fixtures__/clip-spec.json'
import { clipPropsSchema, rankingPropsSchema, type ClipProps, type RankingProps } from './schema'

const defaultProps = clipPropsSchema.parse({
  spec: fixture,
  style: {
    layout: fixture.reframe.auto,
    captionPreset: 'karaoke',
    showHook: true,
    hookTitle: fixture.hookTitle,
    accent: '#FFD400',
    captionPosition: 'lower',
  },
})

// The fixture clip three times, for Studio and still renders.
const rankingDefaults = rankingPropsSchema.parse({
  title: 'Top 3 Oops Moments',
  entries: [3, 2, 1].map(rank => ({
    rank, label: ['Ladder Collapse', 'Cake Hits The Floor', 'Pool Jump Gone Wrong'][3 - rank],
    spec: fixture, style: { ...defaultProps.style, showHook: false },
  })),
})

export const RemotionRoot: React.FC = () => (
  <>
  <Composition
    id="Clip"
    component={ClipComposition}
    schema={clipPropsSchema}
    width={OUT_W}
    height={OUT_H}
    fps={FPS}
    durationInFrames={durationInFrames(defaultProps.spec)}
    defaultProps={defaultProps}
    // Lambda sizes each render from its style's aspect (9:16 when unset).
    calculateMetadata={({ props }: { props: ClipProps }) => ({
      durationInFrames: clipFrames(props.spec, props.style.tighten),
      ...sizeFor(props.style.aspect),
    })}
  />
  <Composition
    id="Ranking"
    component={RankingComposition}
    schema={rankingPropsSchema}
    width={OUT_W}
    height={OUT_H}
    fps={FPS}
    durationInFrames={rankingTimeline(rankingDefaults.entries, FPS, rankingDefaults).total}
    defaultProps={rankingDefaults}
    calculateMetadata={({ props }: { props: RankingProps }) => ({
      durationInFrames: rankingTimeline(props.entries, FPS, props).total,
      ...sizeFor(props.aspect),
    })}
  />
  </>
)
