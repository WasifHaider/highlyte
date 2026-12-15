<template>
  <div class="remotion-preview-wrap" :style="{ aspectRatio: `${size.width} / ${size.height}` }">
    <div ref="host" class="remotion-preview"></div>
    <div v-if="!ready" class="remotion-skeleton skeleton" aria-hidden="true"></div>
  </div>
</template>

<script setup>
// Hosts the Remotion Player (React) inside this Vue app. The composition
// is imported straight from renderer/src, so the preview is the exact
// code Lambda renders.
import { computed, onBeforeUnmount, onMounted, ref, toRaw, watch } from 'vue'
import { createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { Player } from '@remotion/player'
import { ClipComposition } from '@renderer/ClipComposition'
import { FPS, sizeFor } from '@renderer/constants'
import { clipFrames } from '@renderer/lib/tighten'

const props = defineProps({
  spec: { type: Object, required: true },
  clipStyle: { type: Object, required: true },
  autoPlay: { type: Boolean, default: false },
  // The clip's still image, used by the preview as the blurred background
  // behind a fit frame (renders draw that background from the video).
  posterUrl: { type: String, default: null },
  // One blurred still per camera shot (clip_N.shots.jpg), so the background
  // behind a fit frame shows the current shot, as the export does.
  shotsUrl: { type: String, default: null },
  // The trim editor's loop: play only frames inFrame..outFrame, on repeat.
  inFrame: { type: Number, default: null },
  outFrame: { type: Number, default: null },
  loop: { type: Boolean, default: false },
})
// `frame` fires as the Player moves (the trim editor's playhead).
const emit = defineEmits(['frame'])

const host = ref(null)
let root = null
const ready = ref(false)
// The Player API (event-emitter.d.ts) has no "ready"/"canplay" event; it only
// fires `frameupdate` once frames are actually rendered, which may never
// happen before the viewer presses play. So whichever comes first wins: the
// player's own first frameupdate, or two animation frames after mount (long
// enough for React/Remotion's first paint, short enough not to look stuck).
// The callback ref below re-fires on every draw() (a new inline function each
// time, so React re-invokes it even for the same underlying instance), so
// both the instance and the listener are tracked to detach cleanly instead of
// piling up duplicate listeners.
let playerInstance = null
let firstFrameListener = null

function detachFrameListener() {
  if (playerInstance && firstFrameListener) {
    playerInstance.removeEventListener('frameupdate', firstFrameListener)
  }
  firstFrameListener = null
}

// Every frame update goes out as `frame`; one listener per Player instance.
let frameInstance = null
const onFrame = (e) => emit('frame', e.detail.frame)
function trackFrames(instance) {
  if (instance === frameInstance) return
  frameInstance?.removeEventListener('frameupdate', onFrame)
  frameInstance = instance
  instance?.addEventListener('frameupdate', onFrame)
}

// For the trim editor: move the playhead without redrawing (no remount).
function seekTo(frame) { playerInstance?.seekTo(Math.max(0, Math.round(frame))) }
function play() { playerInstance?.play() }
function pause() { playerInstance?.pause() }
defineExpose({ seekTo, play, pause })

function markReady() {
  ready.value = true
  detachFrameListener()
}

// React must receive plain objects, not Vue's reactive proxies.
const plain = (value) => JSON.parse(JSON.stringify(toRaw(value)))

// The serialized props last drawn. The deep watch below also fires when a
// status poll replaces the clip with an identical copy; redrawing then makes
// the Player re-check every media element and can trigger a seek, which
// stutters playback. So only a real change is drawn.
let lastDrawn = null

// The clip's output size (its aspect ratio; 9:16 when the style has none).
const size = computed(() => sizeFor(props.clipStyle?.aspect))

function draw() {
  if (!root) return
  const inputProps = { spec: plain(props.spec), style: plain(props.clipStyle) }
  if (props.posterUrl) inputProps.posterUrl = props.posterUrl
  if (props.shotsUrl) inputProps.shotsUrl = props.shotsUrl
  const durationInFrames = clipFrames(inputProps.spec, inputProps.style.tighten)
  const clampF = (f) => Math.max(0, Math.min(durationInFrames - 1, Math.round(f)))
  const inFrame = props.inFrame == null ? null : clampF(props.inFrame)
  let outFrame = props.outFrame == null ? null : clampF(props.outFrame)
  if (inFrame != null && outFrame != null && outFrame <= inFrame) outFrame = null
  const key = JSON.stringify([inputProps, props.autoPlay, inFrame, outFrame, props.loop])
  if (key === lastDrawn) return
  lastDrawn = key
  root.render(createElement(Player, {
    component: ClipComposition,
    inputProps,
    // Shorter than the clip when tightening cuts pauses (lib/tighten.ts).
    durationInFrames,
    inFrame,
    outFrame,
    loop: props.loop || inFrame != null,
    fps: FPS,
    compositionWidth: size.value.width,
    compositionHeight: size.value.height,
    controls: true,
    autoPlay: props.autoPlay,
    acknowledgeRemotionLicense: true,
    style: { width: '100%' },
    ref: (instance) => {
      if (!instance) return
      playerInstance = instance
      trackFrames(instance)
      if (ready.value || firstFrameListener) return
      firstFrameListener = () => markReady()
      instance.addEventListener('frameupdate', firstFrameListener)
    },
  }))
}

let rafId1 = null
let rafId2 = null

onMounted(() => {
  root = createRoot(host.value)
  draw()
  rafId1 = requestAnimationFrame(() => {
    rafId2 = requestAnimationFrame(markReady)
  })
})
watch(() => [props.spec, props.clipStyle, props.posterUrl, props.shotsUrl, props.inFrame, props.outFrame, props.loop], draw, { deep: true })
onBeforeUnmount(() => {
  if (rafId1 != null) cancelAnimationFrame(rafId1)
  if (rafId2 != null) cancelAnimationFrame(rafId2)
  detachFrameListener()
  trackFrames(null)
  root?.unmount()
  root = null
  lastDrawn = null
})
</script>

<style scoped>
.remotion-preview-wrap { position: relative; width: 100%; border-radius: 10px; overflow: hidden; }
.remotion-preview { width: 100%; height: 100%; background: #000; border-radius: 10px; overflow: hidden; }
.remotion-skeleton { position: absolute; inset: 0; border-radius: 10px; }
</style>
