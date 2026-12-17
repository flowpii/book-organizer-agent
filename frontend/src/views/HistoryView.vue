<template>
  <div>
    <div class="card-header" style="margin-bottom: 14px">
      <div>
        <h3 class="card-title">历史会话</h3>
        <div class="card-sub">共 {{ sessions.length }} 个会话，打开可继续整理或基于报告提问</div>
      </div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap">
        <button class="btn btn-sm" :disabled="loading" @click="load">刷新</button>
        <button class="btn btn-sm btn-primary" :disabled="creating" @click="createAndOpen">
          ＋ 新建会话
        </button>
      </div>
    </div>

    <div v-if="error" class="form-error" style="margin-bottom: 14px">{{ error }}</div>

    <div v-if="loading" class="empty-state"><span class="spinner"></span> 正在加载会话…</div>
    <div v-else-if="!sessions.length" class="card empty-state">
      <div class="empty-icon">💬</div>
      <div>还没有历史会话</div>
      <div>在「智能问答」中发送消息，或点击「新建会话」开始。</div>
      <div style="margin-top: 12px">
        <router-link class="btn btn-primary btn-sm" to="/chat">进入智能问答</router-link>
      </div>
    </div>
    <div v-else class="history-grid">
      <div v-for="s in sessions" :key="s.id" class="session-card">
        <div>
          <div class="session-card-title">{{ s.title || '新会话' }}</div>
          <div class="session-card-id">{{ s.id }}</div>
        </div>
        <div class="session-card-meta">
          创建：{{ formatTime(s.created_at) }} · 更新：{{ formatTime(s.updated_at) }} ·
          {{ s.message_count ?? 0 }} 条消息
        </div>
        <div v-if="s.memory_summary" class="session-card-memory">🧠 {{ s.memory_summary }}</div>
        <div style="display: flex; gap: 6px; flex-wrap: wrap">
          <span v-if="s.last_report_id" class="chip chip-blue">最新报告 {{ s.last_report_id }}</span>
          <span v-else class="chip">暂无报告</span>
        </div>
        <div class="session-card-actions">
          <router-link class="btn btn-sm btn-primary" :to="{ path: '/chat', query: { session: s.id } }">
            💬 打开对话
          </router-link>
          <router-link
            v-if="s.last_report_id"
            class="btn btn-sm"
            :to="`/reports/${s.last_report_id}`"
          >
            📊 查看报告
          </router-link>
          <button
            class="btn btn-sm btn-danger-ghost"
            :disabled="deletingId === s.id"
            @click="remove(s)"
          >
            {{ deletingId === s.id ? '删除中…' : '删除' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { api } from '../api'
import { formatTime } from '../utils/markdown'

const router = useRouter()
const sessions = ref([])
const loading = ref(true)
const error = ref('')
const creating = ref(false)
const deletingId = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const data = await api.sessions(100)
    sessions.value = data.sessions || []
  } catch (err) {
    error.value = (err && err.message) || '加载会话失败'
  } finally {
    loading.value = false
  }
}

async function createAndOpen() {
  if (creating.value) return
  creating.value = true
  error.value = ''
  try {
    const data = await api.createSession('新会话')
    const sid = data.session?.id
    if (sid) router.push({ path: '/chat', query: { session: sid } })
    else await load()
  } catch (err) {
    error.value = (err && err.message) || '新建会话失败'
  } finally {
    creating.value = false
  }
}

async function remove(session) {
  if (deletingId.value) return
  const ok = window.confirm(`确定删除会话「${session.title || session.id}」？该会话的消息记录将一并删除。`)
  if (!ok) return
  deletingId.value = session.id
  error.value = ''
  try {
    await api.deleteSession(session.id)
    sessions.value = sessions.value.filter((s) => s.id !== session.id)
  } catch (err) {
    error.value = (err && err.message) || '删除会话失败'
  } finally {
    deletingId.value = ''
  }
}

onMounted(load)
</script>
