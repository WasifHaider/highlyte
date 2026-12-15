<template>
  <div class="ranking-preview-wrap" :style="{ aspectRatio: size.width + ' / ' + size.height }">
    <div ref="host" class="ranking-preview"></div>
  </div>
</template>

<script setup>
// The whole countdown in the Remotion Player: the same RankingComposition
// the export renders, fed the editor's current order, labels and settings.
import { computed, onBeforeUnmount, onMounted, ref, toRaw, watch } from 'vue'
import { createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { Player } from '@remotion/player'
import { RankingComposition } from '@renderer/RankingComposition'
import { FPS, sizeFor } from '@renderer/constants'
import { rankingTimeline } from '@renderer/lib/ranking'

const props = defineProps({
  // RankingProps (renderer/src/schema.ts)
  rankingProps: { type: Object, required: true },
})

const host = ref(null)
let root = null
let lastDrawn = null
const size = computed(() => sizeFor(props.rankingProps.aspect))
const plain = (value) => JSON.parse(JSON.stringify(toRaw(value)))

function draw() {
  if (!root || !props.rankingProps.entries?.length) return
  const inputProps = plain(props.rankingProps)
  const key = JSON.stringify(inputProps)
  if (key === lastDrawn) return
  lastDrawn = key
  const timeline = rankingTimeline(inputProps.entries, FPS, inputProps)
  root.render(createElement(Player, {
    component: RankingComposition,
    inputProps,
    durationInFrames: timeline.total,
    fps: FPS,
    compositionWidth: size.value.width,
    compositionHeight: size.value.height,
    controls: true,
    acknowledgeRemotionLicense: true,
    style: { width: '100%' },
  }))
}

onMounted(() => {
  root = createRoot(host.value)
  draw()
})
watch(() => props.rankingProps, draw, { deep: true })
onBeforeUnmount(() => {
  const r = root
  root = null
  // Unmounting inside Vue's teardown can race React's own render; defer it.
  setTimeout(() => r?.unmount(), 0)
})
</script>

<style scoped>
.ranking-preview-wrap { width: 100%; background: #000; border-radius: var(--radius); overflow: hidden; }
.ranking-preview { width: 100%; height: 100%; }
</style>
