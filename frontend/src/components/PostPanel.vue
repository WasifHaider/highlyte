<template>
  <div class="post">
    <template v-if="!rules">
      <p class="muted none">No campaign is set for this project. Pick one to get a posting checklist for every clip.</p>
      <div class="pill-group" role="group" aria-label="Campaign">
        <button v-for="o in CAMPAIGN_OPTIONS.filter(o => o.value !== 'none')" :key="o.value" type="button" class="pill"
          @click="jobStore.updateCampaign({ preset: o.value })">{{ o.label }}</button>
      </div>
    </template>
    <template v-else>
      <div class="post-head">
        <span class="chip chip-accent">{{ rules.label }}</span>
        <span class="faint">{{ passed }} of {{ items.length }} done</span>
      </div>
      <ul class="checklist">
        <li v-for="it in items" :key="it.id" :class="{ ok: it.ok }">
          <span class="mark" aria-hidden="true">{{ it.ok ? '✓' : '!' }}</span>
          <span class="label">{{ it.label }}</span>
          <span v-if="it.detail" class="detail faint">{{ it.detail }}</span>
        </li>
      </ul>
      <label class="field">
        <span class="field-label">Post caption for this clip</span>
        <textarea class="input area" rows="3" maxlength="2200" :value="campaign.captions[clip.id] || ''"
          placeholder="What the post says" @input="jobStore.updateCampaign({ captions: { [clip.id]: $event.target.value } })"></textarea>
      </label>
      <p class="faint shared">Disclosure and hashtags are shared by every clip; set them in the export queue.</p>
      <div v-if="text" class="field">
        <span class="field-label">Text to paste</span>
        <pre class="paste">{{ text }}</pre>
        <button type="button" class="btn btn-secondary btn-sm copy" @click="copy">{{ copied ? 'Copied' : 'Copy' }}</button>
      </div>
    </template>
  </div>
</template>

<script setup>
// The editor's Post tab: this clip's campaign checklist and its post text.
import { computed, ref } from 'vue'
import { useJobStore } from '../stores/jobStore'
import { CAMPAIGNS, CAMPAIGN_OPTIONS, campaignChecklist, postText } from '../utils/campaigns'

const props = defineProps({ clip: { type: Object, required: true } })
const jobStore = useJobStore()
const campaign = computed(() => jobStore.campaign)
const rules = computed(() => CAMPAIGNS[campaign.value.preset])
const items = computed(() => campaignChecklist(props.clip, campaign.value, jobStore.renders[props.clip.id]))
const passed = computed(() => items.value.filter(i => i.ok).length)
const text = computed(() => postText(props.clip, campaign.value))
const copied = ref(false)
async function copy() {
  try {
    await navigator.clipboard.writeText(text.value)
    copied.value = true
    setTimeout(() => { copied.value = false }, 1500)
  } catch {
    copied.value = false
  }
}
</script>

<style scoped>
.post { display: flex; flex-direction: column; gap: 14px; }
.none { margin: 0; font-size: 13px; }
.post-head { display: flex; align-items: center; justify-content: space-between; font-size: 12.5px; }
.checklist { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.checklist li { display: grid; grid-template-columns: 20px 1fr auto; align-items: center; gap: 8px; font-size: 13px; }
.mark {
  width: 18px; height: 18px; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center;
  font-size: 11px; font-weight: 700; background: var(--warning-soft); color: var(--warning);
}
.checklist li.ok .mark { background: var(--success-soft); color: var(--success); }
.detail { font-size: 12px; text-align: right; }
.field { display: flex; flex-direction: column; gap: 6px; }
.area { height: auto; padding: 8px 12px; resize: vertical; font: 400 13.5px/1.45 var(--font-sans); }
.shared { margin: -6px 0 0; font-size: 12px; }
.paste {
  margin: 0; white-space: pre-wrap; font: 400 12.5px/1.5 var(--font-sans); background: var(--bg-subtle);
  border: 1px solid var(--border); border-radius: var(--radius); padding: 8px 10px; color: var(--ink-soft);
}
.copy { align-self: flex-start; }
</style>
