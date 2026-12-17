<template>
  <div class="plan-wrap">
    <div class="plan-card executed">
      <div class="plan-head">
        <div>
          <h4>📋 整理报告 · {{ report.status === 'executed' ? '已执行' : statusLabel(report.status) }}</h4>
          <div class="plan-dir">📁 {{ report.directory || '（未知目录）' }}</div>
        </div>
        <div>
          <span v-if="report.id" class="chip chip-blue">{{ report.id }}</span>
          <span class="chip chip-green">✓ 执行完成</span>
        </div>
      </div>

      <div class="plan-body">
        <div class="plan-stats">
          <div class="stat-pill">图书总数<b>{{ summary.total || 0 }}</b></div>
          <div class="stat-pill">已分类<b>{{ summary.classified || 0 }}</b></div>
          <div class="stat-pill">未匹配<b>{{ summary.unmatched || 0 }}</b></div>
          <div class="stat-pill">失败<b>{{ summary.errors || 0 }}</b></div>
          <div class="stat-pill">移动<b>{{ summary.moved || 0 }}</b></div>
          <div class="stat-pill">复制<b>{{ summary.copied || 0 }}</b></div>
          <div class="stat-pill">去重<b>{{ summary.deduplicated || 0 }}</b></div>
          <div class="stat-pill">跳过<b>{{ summary.skipped || 0 }}</b></div>
        </div>

        <div v-if="(report.categories || []).length" class="report-categories">
          <span
            v-for="cat in report.categories"
            :key="cat.name"
            class="chip"
            :class="cat.fallback ? 'chip-amber' : 'chip-blue'"
          >
            {{ cat.name }} · {{ cat.count }} 本{{ cat.fallback ? '（回退）' : '' }}
          </span>
        </div>

        <div v-if="(report.warnings || []).length" class="plan-warnings">
          <div v-for="(w, i) in report.warnings" :key="i">⚠️ {{ w }}</div>
        </div>
      </div>

      <div class="plan-foot">
        <span>生成时间：{{ formatTime(report.generated_at) }}</span>
        <div style="display: flex; gap: 8px; flex-wrap: wrap">
          <router-link
            v-if="report.session_id"
            class="btn btn-sm"
            :to="{ path: '/chat', query: { session: report.session_id } }"
          >
            继续追问
          </router-link>
          <router-link v-if="report.id" class="btn btn-sm btn-primary" :to="`/reports/${report.id}`">
            查看完整报告 →
          </router-link>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

import { formatTime, statusLabel } from '../utils/markdown'

const props = defineProps({
  report: { type: Object, required: true },
})

const summary = computed(() => props.report.summary || {})
</script>
