<template>
  <div class="chat-page">
    <aside class="card chat-sessions">
      <div class="chat-sessions-head">
        <span class="title">会话</span>
        <button class="btn btn-sm btn-primary" @click="newChat">＋ 新对话</button>
      </div>
      <div class="session-list">
        <div v-if="!sessions.length" class="empty-state" style="padding: 20px 8px">
          暂无历史会话<br />发送消息后会自动创建
        </div>
        <div
          v-for="s in sessions"
          :key="s.id"
          class="session-item"
          :class="{ active: s.id === currentSession }"
          @click="openSession(s.id)"
        >
          <div class="session-title">{{ s.title || '新会话' }}</div>
          <div class="session-meta">
            <span>{{ formatTime(s.updated_at) }}</span>
            <span>{{ s.message_count ?? 0 }} 条</span>
          </div>
        </div>
      </div>
    </aside>

    <section class="card chat-panel">
      <div class="chat-head">
        <div style="min-width: 0">
          <div class="chat-title">{{ sessionTitle }}</div>
          <div class="chat-sub">
            {{ currentSession ? `会话 ID：${currentSession}` : '发送消息后自动创建会话' }}
            <span v-if="preferredReportId"> · 将基于报告 {{ preferredReportId }} 回答</span>
          </div>
        </div>
        <div style="display: flex; gap: 6px; flex-wrap: wrap">
          <router-link class="btn btn-sm" to="/organize">📂 目录整理</router-link>
          <button class="btn btn-sm" :disabled="busy" @click="newChat">＋ 新对话</button>
        </div>
      </div>

      <div ref="messagesEl" class="chat-messages">
        <div v-if="loadingSession" class="empty-state">
          <span class="spinner"></span> 正在加载会话…
        </div>
        <template v-else>
          <div v-if="!messages.length" class="chat-empty">
            <div class="empty-icon">📚</div>
            <h3>你好，我是 BookAgent 智能图书整理助手</h3>
            <p>
              用自然语言告诉我本地图书目录路径，我会扫描图书、到豆瓣匹配分类并生成整理计划；
              确认后执行移动 / 复制并生成报告。也可以基于报告继续提问。
            </p>
            <div class="example-grid">
              <button
                v-for="ex in examples"
                :key="ex.text"
                class="example-card"
                @click="useExample(ex.text)"
              >
                <span class="example-tag">{{ ex.tag }}</span>{{ ex.text }}
              </button>
            </div>
          </div>

          <div v-if="pageError" class="form-error" style="margin-bottom: 12px">{{ pageError }}</div>

          <MessageBubble v-for="(m, idx) in messages" :key="idx" :message="m">
            <PlanCard
              v-if="m.plan && !m.report"
              :plan="m.plan"
              :pending="!!m.pending"
              :busy="busy"
              :executing="executingPlan === m"
              @confirm="confirmPending(m, 'confirm')"
              @cancel="confirmPending(m, 'cancel')"
            />
            <ReportCard v-if="m.report" :report="m.report" />
          </MessageBubble>
        </template>
      </div>

      <div class="chat-input-area">
        <div class="quick-prompts">
          <button v-for="q in quickPrompts" :key="q" class="quick-chip" @click="useQuick(q)">
            {{ q }}
          </button>
        </div>
        <div class="chat-input-row">
          <textarea
            ref="inputEl"
            v-model="input"
            rows="1"
            placeholder="输入消息，例如：整理 D:\Books 并解读 / 哪些书没有匹配到分类？"
            @keydown="onKeydown"
            @input="autoGrow"
          ></textarea>
          <button class="btn btn-primary" :disabled="busy || !input.trim()" @click="send()">
            {{ busy ? '处理中…' : '发送' }}
          </button>
        </div>
        <div class="input-hint">
          Enter 发送，Shift + Enter 换行 · 修改本地文件前会先给出计划并等待你确认
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { api } from '../api'
import MessageBubble from '../components/MessageBubble.vue'
import PlanCard from '../components/PlanCard.vue'
import ReportCard from '../components/ReportCard.vue'
import { useAgentStream } from '../composables/useAgentStream'
import { agentDisplay, formatTime } from '../utils/markdown'

const route = useRoute()
const router = useRouter()

const stream = useAgentStream()
const confirmRunner = useAgentStream()

const sessions = ref([])
const currentSession = ref('')
const messages = ref([])
const loadingSession = ref(false)
const pageError = ref('')
const input = ref('')
const preferredReportId = ref(null)
const executingPlan = ref(null)
const messagesEl = ref(null)
const inputEl = ref(null)

const busy = computed(() => stream.streaming.value || confirmRunner.streaming.value)

const sessionTitle = computed(() => {
  const found = sessions.value.find((s) => s.id === currentSession.value)
  if (found && found.title) return found.title
  return currentSession.value ? '对话' : '新对话'
})

const examples = [
  { tag: '整理并解读', text: '整理 D:\\Books 并解读' },
  { tag: '生成计划待确认', text: '整理 D:\\Books，最多2个分类，未匹配的放到未分类' },
  { tag: '了解能力', text: '怎么用' },
  { tag: '基于报告提问', text: '为什么《活着》分到这些分类？' },
]

const quickPrompts = [
  '整理 D:\\Books',
  '刚才整理了多少本？',
  '有哪些分类目录？',
  '哪些书没有匹配到分类？',
  '为什么《活着》分到这些分类？',
  '查看历史报告',
]

function scrollToBottom() {
  nextTick(() => {
    const el = messagesEl.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

function autoGrow(event) {
  const el = event.target
  el.style.height = 'auto'
  el.style.height = Math.min(el.scrollHeight, 140) + 'px'
}

function resetInput() {
  input.value = ''
  nextTick(() => {
    if (inputEl.value) inputEl.value.style.height = 'auto'
  })
}

async function loadSessions() {
  try {
    const data = await api.sessions(50)
    sessions.value = data.sessions || []
  } catch (err) {
    pageError.value = (err && err.message) || '加载会话列表失败'
  }
}

function makeFromHistory(m) {
  const item = {
    role: m.role,
    content: m.content || '',
    agent_type: m.agent_type || null,
    agent_display: m.agent_type ? agentDisplay(m.agent_type) : null,
    routing: null,
    plan: null,
    report: null,
    pending: false,
    streaming: false,
    error: '',
    progress: '',
  }
  return item
}

async function openSession(id) {
  if (!id || busy.value) return
  loadingSession.value = true
  pageError.value = ''
  try {
    const detail = await api.sessionDetail(id)
    currentSession.value = id
    messages.value = (detail.messages || []).map(makeFromHistory)
    if (detail.pending_confirmation) {
      const p = detail.pending_confirmation
      messages.value.push(
        reactive({
          role: 'assistant',
          content: p.prompt || '已生成整理计划，请确认是否执行。',
          agent_type: 'organizer',
          agent_display: '图书整理 Agent',
          routing: null,
          plan: p.plan,
          report: null,
          pending: true,
          streaming: false,
          error: '',
          progress: '',
        })
      )
      scrollToBottom()
    }
    if (route.query.session !== id) {
      const query = { session: id }
      if (route.query.report) query.report = route.query.report
      router.replace({ path: '/chat', query })
    }
  } catch (err) {
    pageError.value = (err && err.message) || '加载会话失败'
  } finally {
    loadingSession.value = false
  }
}

function newChat() {
  if (busy.value) return
  currentSession.value = ''
  messages.value = []
  pageError.value = ''
  if (route.query.session) router.replace({ path: '/chat' })
  nextTick(() => inputEl.value && inputEl.value.focus())
}

function fillInput(text) {
  input.value = text
  nextTick(() => {
    if (inputEl.value) {
      inputEl.value.focus()
      inputEl.value.style.height = 'auto'
      inputEl.value.style.height = Math.min(inputEl.value.scrollHeight, 140) + 'px'
    }
  })
}

function useExample(text) {
  if (busy.value) return
  if (text.includes('D:\\')) fillInput(text)
  else send(text)
}

function useQuick(text) {
  if (busy.value) return
  if (text.includes('D:\\')) fillInput(text)
  else send(text)
}

function onKeydown(event) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    send()
  }
}

async function send(text) {
  const content = (text !== undefined ? text : input.value).trim()
  if (!content || busy.value) return
  if (text === undefined) resetInput()
  pageError.value = ''
  messages.value.forEach((m) => {
    if (m.pending) m.pending = false
  })
  messages.value.push({ role: 'user', content, streaming: false })
  scrollToBottom()

  const payload = { message: content }
  if (currentSession.value) payload.session_id = currentSession.value
  if (preferredReportId.value) {
    payload.preferred_report_id = preferredReportId.value
    preferredReportId.value = null
  }

  let assistant = null
  const ensureAssistant = (routing) => {
    if (!assistant) {
      assistant = reactive({
        role: 'assistant',
        content: '',
        agent_type: routing?.agent_type || 'assistant',
        agent_display: routing?.agent_display || '智能助手',
        routing: routing || null,
        plan: null,
        report: null,
        pending: false,
        streaming: true,
        error: '',
        progress: '',
        itemProgress: '',
      })
      messages.value.push(assistant)
    }
    return assistant
  }

  await stream.run('/api/v1/chat/stream', payload, (ev) => {
    switch (ev.type) {
      case 'routing_decision':
        if (!assistant) {
          ensureAssistant(ev)
        } else {
          assistant.routing = ev
          assistant.agent_type = ev.agent_type
          assistant.agent_display = ev.agent_display
        }
        break
      case 'progress': {
        const msg = ensureAssistant()
        msg.progress = ev.message || ''
        scrollToBottom()
        break
      }
      case 'item': {
        const msg = ensureAssistant()
        const name = ev.item?.file ? ` ${ev.item.file}` : ''
        msg.itemProgress = `已分析 ${ev.index}/${ev.total}${name}`
        scrollToBottom()
        break
      }
      case 'plan': {
        const msg = ensureAssistant()
        msg.plan = ev.plan
        msg.progress = ''
        scrollToBottom()
        break
      }
      case 'interrupt': {
        const msg = ensureAssistant()
        if (ev.plan) msg.plan = ev.plan
        msg.pending = true
        msg.content = ev.prompt || '已生成整理计划，请确认是否执行。'
        msg.streaming = false
        msg.progress = ''
        msg.itemProgress = ''
        scrollToBottom()
        break
      }
      case 'token': {
        const msg = ensureAssistant()
        msg.content += ev.content || ''
        scrollToBottom()
        break
      }
      case 'report': {
        const msg = ensureAssistant()
        msg.report = ev.report
        scrollToBottom()
        break
      }
      case 'meta': {
        const msg = ensureAssistant()
        if (ev.session_id) currentSession.value = ev.session_id
        if (ev.pending_confirmation) msg.pending = true
        if (ev.report_id) msg.report_id = ev.report_id
        break
      }
      case 'error': {
        const msg = ensureAssistant()
        msg.error = ev.message || '处理失败'
        msg.pending = false
        msg.streaming = false
        break
      }
      case 'done': {
        if (ev.session_id) currentSession.value = ev.session_id
        if (assistant) {
          assistant.streaming = false
          assistant.progress = ''
          assistant.itemProgress = ''
        }
        break
      }
      default:
        break
    }
  })

  if (stream.error.value) {
    const msg = ensureAssistant()
    msg.error = stream.error.value
    msg.streaming = false
    msg.pending = false
  }
  if (assistant) {
    assistant.streaming = false
    assistant.progress = ''
  }
  scrollToBottom()
  await loadSessions()
}

async function confirmPending(planMsg, action) {
  if (busy.value) return
  const sid = currentSession.value
  if (!sid) {
    pageError.value = '会话已失效，请重新发起整理。'
    return
  }
  pageError.value = ''
  planMsg.pending = false
  executingPlan.value = planMsg
  const assistant = reactive({
    role: 'assistant',
    content: '',
    agent_type: 'organizer',
    agent_display: '图书整理 Agent',
    routing: {
      agent_type: 'organizer',
      agent_display: '图书整理 Agent',
      execution_mode: 'single',
      reason: action === 'confirm' ? '已确认整理计划，开始执行文件操作' : '已取消整理计划',
    },
    plan: null,
    report: null,
    pending: false,
    streaming: true,
    error: '',
    progress: '',
    itemProgress: '',
  })
  messages.value.push(assistant)
  scrollToBottom()

  await confirmRunner.run('/api/v1/chat/confirm', { session_id: sid, action }, (ev) => {
    switch (ev.type) {
      case 'progress':
        assistant.progress = ev.message || ''
        scrollToBottom()
        break
      case 'token':
        assistant.content += ev.content || ''
        scrollToBottom()
        break
      case 'report':
        assistant.report = ev.report
        scrollToBottom()
        break
      case 'meta':
        if (ev.report_id) assistant.report_id = ev.report_id
        break
      case 'error':
        assistant.error = ev.message || '执行失败'
        break
      case 'done':
        assistant.streaming = false
        assistant.progress = ''
        break
      default:
        break
    }
  })
  if (confirmRunner.error.value) assistant.error = confirmRunner.error.value
  assistant.streaming = false
  assistant.progress = ''
  executingPlan.value = null
  scrollToBottom()
  await loadSessions()
}

watch(
  () => route.query.session,
  (val) => {
    if (val && String(val) !== currentSession.value && !busy.value) {
      openSession(String(val))
    }
  }
)

onMounted(async () => {
  await loadSessions()
  const sid = route.query.session
  if (sid) await openSession(String(sid))
  if (route.query.report) preferredReportId.value = String(route.query.report)
  scrollToBottom()
})
</script>
