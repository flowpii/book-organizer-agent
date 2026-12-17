<template>
  <div class="plan-wrap">
    <div class="plan-card" :class="{ executed: isReport }">
      <div class="plan-head">
        <div>
          <h4>
            {{ isReport ? '📋 整理执行结果' : pending ? '🗂 整理计划 · 待确认' : '🗂 整理计划' }}
          </h4>
          <div class="plan-dir">📁 {{ directory || '（未知目录）' }}</div>
        </div>
        <div>
          <span v-if="isReport && report.id" class="chip chip-blue">{{ report.id }}</span>
          <span v-if="!isReport && pending" class="chip chip-amber">等待人工确认</span>
          <span v-else-if="!isReport && plan && plan.can_execute === false" class="chip chip-amber">
            没有可执行操作
          </span>
        </div>
      </div>

      <div class="plan-body">
        <div class="plan-stats">
          <div class="stat-pill">图书总数<b>{{ summary.total || 0 }}</b></div>
          <div class="stat-pill">已分类<b>{{ summary.classified || 0 }}</b></div>
          <div class="stat-pill">未匹配<b>{{ summary.unmatched || 0 }}</b></div>
          <div class="stat-pill">失败<b>{{ summary.errors || 0 }}</b></div>
          <template v-if="isReport">
            <div class="stat-pill">移动<b>{{ summary.moved || 0 }}</b></div>
            <div class="stat-pill">复制<b>{{ summary.copied || 0 }}</b></div>
            <div class="stat-pill">去重<b>{{ summary.deduplicated || 0 }}</b></div>
            <div class="stat-pill">跳过<b>{{ summary.skipped || 0 }}</b></div>
          </template>
          <template v-else-if="actions">
            <div class="stat-pill">移动<b>{{ actions.move || 0 }}</b></div>
            <div class="stat-pill">复制<b>{{ actions.copy || 0 }}</b></div>
            <div class="stat-pill">跳过<b>{{ actions.skip || 0 }}</b></div>
            <div class="stat-pill">不变<b>{{ actions.untouched || 0 }}</b></div>
          </template>
        </div>

        <div v-if="warnings.length" class="plan-warnings">
          <div v-for="(w, i) in warnings" :key="i">⚠️ {{ w }}</div>
        </div>

        <div v-if="categories.length && isReport" class="report-categories">
          <span
            v-for="cat in categories"
            :key="cat.name"
            class="chip"
            :class="cat.fallback ? 'chip-amber' : 'chip-blue'"
          >
            {{ cat.name }} · {{ cat.count }} 本{{ cat.fallback ? '（回退）' : '' }}
          </span>
        </div>

        <div v-if="items.length" class="plan-table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>文件</th>
                <th>状态</th>
                <th>分类</th>
                <th>目标 / 结果</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in items" :key="item.file">
                <td class="file-cell">
                  {{ item.file }}
                  <div v-if="item.title || item.author" class="sub-cell">
                    {{ item.title }}<span v-if="item.author"> · {{ item.author }}</span>
                    <span v-if="item.subject_id"> · 豆瓣 {{ item.subject_id }}</span>
                  </div>
                </td>
                <td>
                  <span class="chip" :class="statusChip(item)">
                    {{ itemResultLabel(item) }}
                  </span>
                  <div v-if="item.fallback" class="sub-cell">未匹配回退</div>
                </td>
                <td>
                  <template v-if="(item.categories || []).length">
                    <span
                      v-for="cat in item.categories"
                      :key="cat"
                      class="chip"
                      :class="item.fallback ? 'chip-amber' : 'chip-blue'"
                    >
                      {{ cat }}
                    </span>
                  </template>
                  <span v-else class="sub-cell">—</span>
                  <div v-if="(item.tags || []).length" class="sub-cell">
                    标签：{{ item.tags.join(' / ') }}
                  </div>
                </td>
                <td>
                  <ul v-if="(item.targets || []).length" class="dest-list">
                    <li v-for="t in item.targets" :key="t.dest">
                      {{ targetAction(t) }} → {{ t.dest }}
                    </li>
                  </ul>
                  <div v-else-if="item.result_message" class="sub-cell">{{ item.result_message }}</div>
                  <div v-else-if="item.error" class="sub-cell" style="color: var(--red)">
                    {{ item.error }}
                  </div>
                  <div v-else-if="item.message" class="sub-cell">{{ item.message }}</div>
                  <div v-if="item.result_message && (item.targets || []).length" class="sub-cell">
                    {{ item.result_message }}
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="empty-state">没有图书明细。</div>
      </div>

      <div v-if="pending && !isReport" class="plan-actions">
        <span class="hint">
          确认后将修改本地文件：单分类移动到类别目录，多标签复制到每个类别目录并删除源文件。
        </span>
        <button class="btn btn-danger-ghost" :disabled="busy" @click="$emit('cancel')">
          取消
        </button>
        <button class="btn btn-primary" :disabled="busy" @click="$emit('confirm')">
          确认执行
        </button>
      </div>

      <div v-else-if="isReport" class="plan-foot">
        <span>报告生成时间：{{ formatTime(report.generated_at) }}</span>
        <router-link v-if="report.id && !hideReportLink" class="btn btn-sm" :to="`/reports/${report.id}`">
          查看完整报告 →
        </router-link>
      </div>
      <div v-else-if="plan && plan.can_execute === false" class="plan-foot">
        <span>当前计划没有可执行的文件操作。</span>
      </div>
      <div v-else-if="plan && !isReport && !pending" class="plan-foot">
        <span>{{ executing ? '正在执行整理计划…' : '该计划未执行（已取消或已过期）。' }}</span>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

import { formatTime, statusLabel, statusTone } from '../utils/markdown'

const props = defineProps({
  plan: { type: Object, default: null },
  report: { type: Object, default: null },
  pending: { type: Boolean, default: false },
  busy: { type: Boolean, default: false },
  executing: { type: Boolean, default: false },
  hideReportLink: { type: Boolean, default: false },
})
defineEmits(['confirm', 'cancel'])

const isReport = computed(() => !!props.report)
const data = computed(() => props.report || props.plan || {})
const directory = computed(() => data.value.directory || '')
const items = computed(() => data.value.items || [])
const warnings = computed(() => data.value.warnings || [])
const categories = computed(() => data.value.categories || [])
const actions = computed(() => data.value.actions_preview || null)

const summary = computed(() => {
  const s = data.value.summary
  if (s) return s
  return {
    total: data.value.total || 0,
    classified: data.value.classified || 0,
    unmatched: data.value.unmatched || 0,
    errors: data.value.errors || 0,
    moved: data.value.moved || 0,
    copied: data.value.copied || 0,
    deduplicated: data.value.deduplicated || 0,
    skipped: data.value.skipped || 0,
  }
})

function itemResultLabel(item) {
  if (item.result) return statusLabel(item.result)
  return statusLabel(item.status)
}

function statusChip(item) {
  if (item.result) return statusTone(item.result)
  return statusTone(item.status)
}

function targetAction(target) {
  if (target.mode === 'rename') return '重命名'
  return statusLabel(target.action || target.mode)
}
</script>
