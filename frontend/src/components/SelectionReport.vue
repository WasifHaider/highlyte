<template>
  <div v-if="report" class="selection-report">
    <div v-if="skipped.length" class="sr-banner" role="status">
      <p class="sr-title">
        Only {{ minutes(report.analysedS) }} of {{ minutes(report.totalS) }} were analysed
      </p>
      <p class="sr-msg">
        Skipped
        <span v-for="(s, i) in skipped" :key="i">{{ i ? ', ' : '' }}{{ clock(s.start) }}–{{ clock(s.end) }} ({{ s.reason }})</span>.
        Moments in those parts can't be picked.
        <template v-if="limitHit">Groq's free daily limit resets within 24 hours; retry selection then to analyse the rest.</template>
      </p>
    </div>

    <p v-if="report.contentType" class="sr-meta">
      Clips picked for a {{ TYPE_LABELS[report.contentType] || report.contentType }}
      · {{ report.calls ?? 0 }} Groq call{{ report.calls === 1 ? '' : 's' }}<template v-if="report.cachedWindows">,
      {{ report.cachedWindows }} part{{ report.cachedWindows === 1 ? '' : 's' }} reused</template><template v-if="report.reranked">
      · best picks compared side by side</template>
    </p>

    <details v-if="rejectTotal" class="sr-why">
      <summary>Why weren't other moments picked? ({{ rejectTotal }} dropped)</summary>
      <ul class="sr-counts">
        <li v-for="[reason, n] in counts" :key="reason"><strong>{{ n }}</strong> {{ label(reason) }}</li>
      </ul>
      <ul class="sr-samples">
        <li v-for="(s, i) in report.rejects.samples" :key="i">
          <span class="sr-time">{{ clock(s.start) }}–{{ clock(s.end) }}</span>
          <span class="sr-reason">{{ label(s.reason) }}</span>
          <span class="sr-text">“{{ s.text }}…”</span>
        </li>
      </ul>
    </details>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({ report: { type: Object, default: null } })

// Plain-language reasons for the codes selection.build_report writes.
const LABELS = {
  below_bar: 'scored below the bar',
  overlaps_better: 'overlapped a better clip',
  not_needed: 'more than the clip limit',
  filler_start: 'started on a filler word',
  hanging_end: 'ended mid-thought',
  too_short: 'too short',
  too_long: 'too long',
  late_speech: 'speech starts too late',
  low_confidence: 'unclear audio',
  weak_hook: 'weak opening line',
  no_payoff: 'no payoff',
}
const TYPE_LABELS = { podcast: 'podcast', stream: 'stream / gaming video', talk: 'talk', other: 'video' }
const label = (r) => LABELS[r] || r.replaceAll('_', ' ')

const skipped = computed(() => props.report?.skipped || [])
const limitHit = computed(() => skipped.value.some((s) => s.reason.includes('daily limit')))
const counts = computed(() =>
  Object.entries(props.report?.rejects?.counts || {}).sort((a, b) => b[1] - a[1]))
const rejectTotal = computed(() => counts.value.reduce((n, [, c]) => n + c, 0))

function clock(s) {
  const t = Math.max(0, Math.round(s || 0))
  const h = Math.floor(t / 3600)
  const m = Math.floor((t % 3600) / 60)
  const sec = String(t % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`
}
function minutes(s) {
  const m = Math.round((s || 0) / 60)
  return m < 1 ? `${Math.round(s || 0)} s` : `${m} min`
}
</script>

<style scoped>
.selection-report { margin: 0 0 24px; display: flex; flex-direction: column; gap: 10px; }
.sr-banner {
  padding: 14px 16px; border-radius: 10px;
  background: var(--warning-soft); border: 1px solid color-mix(in srgb, var(--warning) 30%, transparent);
}
.sr-title { margin: 0 0 4px; font-size: 14px; font-weight: 600; color: var(--warning); }
.sr-msg { margin: 0; font-size: 13px; color: var(--ink-soft); }
.sr-meta { margin: 0; font-size: 12.5px; color: var(--ink-faint); }
.sr-why { font-size: 13px; color: var(--ink-soft); }
.sr-why summary { cursor: pointer; color: var(--ink-faint); }
.sr-counts, .sr-samples { margin: 8px 0 0; padding-left: 18px; }
.sr-samples li { margin: 4px 0; display: flex; gap: 8px; flex-wrap: wrap; }
.sr-time { font-variant-numeric: tabular-nums; color: var(--ink-faint); }
.sr-reason { font-weight: 500; }
.sr-text { color: var(--ink-faint); }
</style>
