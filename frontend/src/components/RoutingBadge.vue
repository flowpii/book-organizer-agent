<template>
  <div v-if="routing" class="routing-bar">
    <span>{{ icon }}</span>
    <span class="routing-agent">{{ routing.agent_display || '智能助手' }}</span>
    <span class="routing-mode">{{ modeLabel }}</span>
    <span v-if="pipelineLabel" class="routing-pipeline">{{ pipelineLabel }}</span>
    <span v-if="routing.reason" class="routing-reason">· {{ routing.reason }}</span>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  routing: { type: Object, default: null },
})

const icon = computed(() => {
  const type = props.routing?.agent_type
  if (type === 'organizer') return '📚'
  if (type === 'librarian') return '💬'
  return '🤖'
})

const modeLabel = computed(() => {
  const mode = props.routing?.execution_mode
  if (mode === 'pipeline') return '多 Agent 流水线'
  if (mode === 'clarify') return '需要补充信息'
  return '单 Agent'
})

const pipelineLabel = computed(() => {
  const pipeline = props.routing?.pipeline
  if (pipeline === 'organize_and_explain') return '整理并解读'
  return pipeline ? String(pipeline) : ''
})
</script>
