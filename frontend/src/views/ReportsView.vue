<template>
  <div>
    <div class="card-header" style="margin-bottom: 14px">
      <div>
        <h3 class="card-title">全部整理报告</h3>
        <div class="card-sub">共 {{ reports.length }} 份报告，点击卡片查看逐本明细</div>
      </div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap">
        <button class="btn btn-sm" :disabled="loading" @click="load">刷新</button>
        <router-link class="btn btn-sm btn-primary" to="/organize">📂 新建整理</router-link>
      </div>
    </div>

    <div v-if="error" class="form-error" style="margin-bottom: 14px">{{ error }}</div>

    <div v-if="loading" class="empty-state">
      <span class="spinner"></span> 正在加载报告…
    </div>
    <div v-else-if="!reports.length" class="card empty-state">
      <div class="empty-icon">📭</div>
      <div>还没有整理报告</div>
      <div>完成一次目录整理后，报告会自动保存在这里。</div>
      <div style="margin-top: 12px; display: flex; gap: 8px; justify-content: center">
        <router-link class="btn btn-primary btn-sm" to="/organize">开始整理</router-link>
        <router-link class="btn btn-sm" to="/chat">用对话整理</router-link>
      </div>
    </div>
    <div v-else class="report-grid">
      <div
        v-for="rep in reports"
        :key="rep.id"
        class="report-item"
        @click="$router.push(`/reports/${rep.id}`)"
      >
        <div style="display: flex; justify-content: space-between; align-items: center; gap: 8px">
          <span class="report-id">{{ rep.id }}</span>
          <span class="chip" :class="rep.executed ? 'chip-green' : 'chip-amber'">
            {{ rep.executed ? '已执行' : statusLabel(rep.status) }}
          </span>
        </div>
        <div class="report-dir">📁 {{ rep.directory || '（未知目录）' }}</div>
        <div class="report-stats-row">
          <span class="chip chip-blue">共 {{ rep.summary?.total ?? 0 }} 本</span>
          <span class="chip chip-green">已分类 {{ rep.summary?.classified ?? 0 }}</span>
          <span class="chip chip-blue">移动 {{ rep.summary?.moved ?? 0 }}</span>
          <span class="chip chip-blue">复制 {{ rep.summary?.copied ?? 0 }}</span>
          <span v-if="rep.summary?.deduplicated" class="chip chip-purple">
            去重 {{ rep.summary.deduplicated }}
          </span>
          <span v-if="rep.summary?.unmatched" class="chip chip-amber">
            未匹配 {{ rep.summary.unmatched }}
          </span>
          <span v-if="rep.summary?.errors" class="chip chip-red">
            失败 {{ rep.summary.errors }}
          </span>
        </div>
        <div v-if="(rep.categories || []).length" class="report-stats-row">
          <span v-for="cat in rep.categories" :key="cat" class="chip">{{ cat }}</span>
        </div>
        <div class="report-meta">
          <span>🕒 {{ formatTime(rep.created_at) }}</span>
          <span v-if="rep.session_id">💬 {{ rep.session_id }}</span>
          <span style="margin-left: auto; color: var(--blue-600)">查看详情 →</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'

import { api } from '../api'
import { formatTime, statusLabel } from '../utils/markdown'

const reports = ref([])
const loading = ref(true)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const data = await api.reports({ limit: 100 })
    reports.value = data.reports || []
  } catch (err) {
    error.value = (err && err.message) || '加载报告失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>
