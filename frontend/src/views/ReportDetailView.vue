<template>
  <div>
    <div class="detail-head">
      <div style="min-width: 0">
        <div class="detail-title">
          {{ record?.directory || '整理报告' }}
          <span v-if="record?.id" class="chip chip-blue">{{ record.id }}</span>
        </div>
        <div class="detail-sub">
          <span v-if="record">生成时间：{{ formatTime(record.created_at) }}</span>
          <span v-if="record?.session_id"> · 会话：{{ record.session_id }}</span>
          <span v-if="full?.executed"> · 已执行</span>
        </div>
      </div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap">
        <router-link class="btn" to="/reports">← 返回报告列表</router-link>
        <router-link
          v-if="record?.session_id"
          class="btn btn-primary"
          :to="{ path: '/chat', query: { session: record.session_id, report: record.id } }"
        >
          💬 基于此报告提问
        </router-link>
      </div>
    </div>

    <div v-if="loading" class="card empty-state"><span class="spinner"></span> 正在加载报告…</div>
    <div v-else-if="error" class="card empty-state">
      <div class="empty-icon">⚠️</div>
      <div>{{ error }}</div>
      <div style="margin-top: 10px"><router-link class="btn btn-sm" to="/reports">返回报告列表</router-link></div>
    </div>

    <template v-else-if="record">
      <section class="stats-grid cols-auto">
        <div class="stat-card">
          <div class="stat-label">图书总数</div>
          <div class="stat-value">{{ summary.total ?? 0 }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">已分类</div>
          <div class="stat-value" style="color: var(--green)">{{ summary.classified ?? 0 }}</div>
          <div class="stat-sub">未匹配 {{ summary.unmatched ?? 0 }} · 失败 {{ summary.errors ?? 0 }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">移动</div>
          <div class="stat-value">{{ summary.moved ?? 0 }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">复制</div>
          <div class="stat-value">{{ summary.copied ?? 0 }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">去重 / 跳过</div>
          <div class="stat-value">{{ summary.deduplicated ?? 0 }} / {{ summary.skipped ?? 0 }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">分类目录</div>
          <div class="stat-value">{{ groups.length }}</div>
        </div>
      </section>

      <PlanCard v-if="full && (full.items || []).length" :report="full" hide-report-link />

      <div class="grid-2" style="margin-top: 18px">
        <section class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">分类目录分布</h3>
              <div class="card-sub">共 {{ groups.length }} 个类别目录</div>
            </div>
          </div>
          <div v-if="!groups.length" class="empty-state">本次整理没有创建分类目录。</div>
          <div v-for="g in groups" :key="g.name" class="list-item">
            <div style="min-width: 0">
              <div class="list-title">
                {{ g.name }}
                <span class="chip chip-blue">{{ g.count ?? 0 }} 本</span>
                <span v-if="g.fallback" class="chip chip-amber">未匹配回退</span>
              </div>
              <div class="list-meta">{{ (g.files || []).join('、') }}</div>
            </div>
          </div>
        </section>

        <section class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">整理选项</h3>
              <div class="card-sub">本次执行使用的参数</div>
            </div>
          </div>
          <div class="info-row">
            <span class="label">最多分类数</span>
            <span class="value">{{ options.max_tags === 0 ? '不限' : options.max_tags ?? '-' }}</span>
          </div>
          <div class="info-row">
            <span class="label">标签策略</span>
            <span class="value">{{ options.strategy === 'top' ? '按豆瓣标签顺序（top）' : '智能筛选（smart）' }}</span>
          </div>
          <div class="info-row">
            <span class="label">保留源文件</span>
            <span class="value">{{ options.keep_source ? '是（只复制不删除）' : '否（复制后删除源文件）' }}</span>
          </div>
          <div class="info-row">
            <span class="label">同名冲突</span>
            <span class="value">{{ options.on_conflict || 'rename' }}</span>
          </div>
          <div class="info-row">
            <span class="label">未匹配回退目录</span>
            <span class="value">{{ options.unmatched_dir || '（保留在根目录）' }}</span>
          </div>
          <div v-if="record.session_id" class="info-row">
            <span class="label">来源会话</span>
            <span class="value">{{ record.session_id }}</span>
          </div>
        </section>
      </div>

      <section v-if="record.markdown" class="card" style="margin-top: 18px">
        <div class="card-header">
          <div>
            <h3 class="card-title">报告原文（Markdown）</h3>
            <div class="card-sub">由报告生成节点输出，可复制归档</div>
          </div>
          <button class="btn btn-sm" @click="copyMarkdown">{{ copied ? '已复制 ✓' : '复制 Markdown' }}</button>
        </div>
        <div class="md-card" v-html="renderedMarkdown"></div>
      </section>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import { api } from '../api'
import PlanCard from '../components/PlanCard.vue'
import { formatTime, renderMarkdown } from '../utils/markdown'

const route = useRoute()
const loading = ref(true)
const error = ref('')
const record = ref(null)
const copied = ref(false)

const full = computed(() => record.value?.report || null)
const summary = computed(() => full.value?.summary || record.value?.summary || {})
const groups = computed(() => full.value?.categories || [])
const options = computed(() => full.value?.options || {})
const renderedMarkdown = computed(() => renderMarkdown(record.value?.markdown || ''))

async function load() {
  loading.value = true
  error.value = ''
  record.value = null
  try {
    const data = await api.report(String(route.params.id))
    record.value = data.report
  } catch (err) {
    error.value = (err && err.message) || '加载报告失败'
  } finally {
    loading.value = false
  }
}

async function copyMarkdown() {
  const text = record.value?.markdown || ''
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text)
    } else {
      const el = document.createElement('textarea')
      el.value = text
      document.body.appendChild(el)
      el.select()
      document.execCommand('copy')
      document.body.removeChild(el)
    }
    copied.value = true
    setTimeout(() => {
      copied.value = false
    }, 1800)
  } catch {
    copied.value = false
  }
}

onMounted(load)
</script>
