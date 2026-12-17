<template>
  <div class="msg-row" :class="message.role">
    <div class="msg-avatar">{{ avatar }}</div>
    <div class="msg-main">
      <div class="msg-head">
        <span class="msg-name">{{ displayName }}</span>
        <span
          v-if="message.role === 'assistant' && message.agent_type"
          class="agent-tag"
          :class="message.agent_type"
        >
          {{ message.agent_display || agentDisplay(message.agent_type) }}
        </span>
      </div>

      <RoutingBadge v-if="message.routing" :routing="message.routing" />

      <div
        v-if="message.content || (message.streaming && !message.plan && !message.report)"
        class="bubble"
      >
        <template v-if="message.role === 'assistant'">
          <div v-if="message.content" class="md" v-html="rendered"></div>
          <span v-else class="typing">正在思考…</span>
        </template>
        <template v-else>{{ message.content }}</template>
      </div>

      <!-- 计划 / 报告卡片等扩展内容 -->
      <slot />

      <div v-if="message.error" class="msg-error">⚠️ {{ message.error }}</div>

      <div
        v-if="message.streaming && (message.plan || message.report || message.progress || message.itemProgress)"
        class="msg-progress"
      >
        <span class="spinner"></span>
        <span>{{ message.progress || message.itemProgress || '正在处理…' }}</span>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

import { agentDisplay, agentIcon, renderMarkdown } from '../utils/markdown'
import RoutingBadge from './RoutingBadge.vue'

const props = defineProps({
  message: { type: Object, required: true },
})

const displayName = computed(() => {
  if (props.message.role === 'user') return '我'
  return props.message.agent_display || agentDisplay(props.message.agent_type)
})

const avatar = computed(() => {
  if (props.message.role === 'user') return '👤'
  return agentIcon(props.message.agent_type)
})

const rendered = computed(() => renderMarkdown(props.message.content || ''))
</script>
