<template>
  <div class="organize-grid">
    <section class="card">
      <div class="card-header">
        <div>
          <h3 class="card-title">整理参数</h3>
          <div class="card-sub">直接调用图书整理 Agent（结构化参数）</div>
        </div>
      </div>

      <form @submit.prevent="submit">
        <div class="form-grid">
          <div class="form-field full">
            <label for="org-dir">本地目录路径</label>
            <input
              id="org-dir"
              v-model="form.directory"
              type="text"
              placeholder="例如：D:\Books 或 /home/user/books"
              autocomplete="off"
              spellcheck="false"
            />
            <div class="field-hint">
              填写后端所在机器可访问的本地目录；支持 epub / pdf / mobi / azw3 / txt 等常见电子书格式。
            </div>
          </div>

          <div class="form-field">
            <label for="org-max-tags">最多分类数</label>
            <input id="org-max-tags" v-model.number="form.max_tags" type="number" min="0" max="20" />
            <div class="field-hint">0 表示不限制，默认 3</div>
          </div>

          <div class="form-field">
            <label for="org-strategy">标签筛选策略</label>
            <select id="org-strategy" v-model="form.strategy">
              <option value="smart">智能筛选（推荐）</option>
              <option value="top">按豆瓣标签顺序</option>
            </select>
            <div class="field-hint">智能筛选会过滤作者、出版社等噪声标签</div>
          </div>

          <div class="form-field">
            <label for="org-conflict">同名冲突处理</label>
            <select id="org-conflict" v-model="form.on_conflict">
              <option value="rename">自动重命名（推荐）</option>
              <option value="skip">跳过冲突文件</option>
              <option value="overwrite">覆盖同名文件</option>
            </select>
          </div>

          <div class="form-field">
            <label for="org-unmatched">未匹配回退目录</label>
            <input
              id="org-unmatched"
              v-model="form.unmatched_dir"
              type="text"
              placeholder="留空则保留在根目录"
              autocomplete="off"
            />
            <div class="field-hint">例如填写「未分类」</div>
          </div>

          <div class="form-field full">
            <label class="checkbox-row">
              <input v-model="form.keep_source" type="checkbox" />
              保留源文件（只复制，不删除源文件）
            </label>
          </div>

          <div class="form-field full">
            <label class="checkbox-row">
              <input v-model="form.auto_confirm" type="checkbox" />
              生成计划后直接执行（跳过人工确认）
            </label>
            <div class="field-hint">
              默认关闭：会先展示整理计划与目标路径，由你点击「确认执行」后才修改文件。
            </div>
          </div>
        </div>

        <div v-if="formError" class="form-error">{{ formError }}</div>

        <div style="display: flex; gap: 8px; flex-wrap: wrap; margin-top: 18px">
          <button class="btn btn-primary btn-lg" type="submit" :disabled="busy">
            <span v-if="busy" class="spinner"></span>
            {{ busy ? '正在处理…' : form.auto_confirm ? '🚀 生成计划并直接执行' : '🔍 生成整理计划' }}
          </button>
          <button class="btn btn-lg" type="button" :disabled="busy" @click="resetForm">重置</button>
        </div>
      </form>

      <div class="guide-callout" style="margin-top: 18px">
        <strong>整理规则：</strong>在根目录下创建类别目录；单分类移动到对应目录；
        多标签复制到每个类别目录后删除源文件（可保留源文件）；未匹配或失败的图书保留在根目录（或回退目录）。
      </div>
    </section>

    <section class="card result-panel">
      <div class="card-header">
        <div>
          <h3 class="card-title">整理过程与结果</h3>
          <div class="card-sub">
            SSE 实时推送：扫描 → 豆瓣匹配 → 计划 → 确认 → 执行 → 报告
          </div>
        </div>
        <div class="runner-status">
          <span v-if="busy" class="spinner"></span>
          <span>{{ statusText }}</span>
        </div>
      </div>

      <div v-if="!started" class="empty-state">
        <div class="empty-icon">📂</div>
        <div>在左侧填写目录路径与选项，生成整理计划</div>
        <div>生成后可先查看逐本分类与目标位置，再决定是否执行。</div>
      </div>

      <template v-else>
        <RoutingBadge v-if="routing" :routing="routing" />

        <div v-if="progressList.length" class="progress-panel">
          <div v-for="(p, i) in progressList" :key="i" class="progress-line">
            <span class="progress-stage">{{ p.stage }}</span>
            <span>{{ p.message }}</span>
          </div>
        </div>

        <div v-if="error" class="form-error" style="margin-bottom: 12px">{{ error }}</div>

        <PlanCard
          v-if="plan && !report && !pending"
          :plan="plan"
          :pending="false"
          :executing="executingPlan"
        />
        <template v-if="!report">
          <PlanCard
            v-if="plan && pending"
            :plan="plan"
            :pending="true"
            :busy="busy"
            @confirm="confirmPlan('confirm')"
            @cancel="confirmPlan('cancel')"
          />
        </template>

        <div v-if="answer && !report" class="card" style="margin-top: 12px; box-shadow: none">
          <div class="md-card" v-html="renderedAnswer"></div>
        </div>

        <ReportCard v-if="report" :report="report" />

        <div
          v-if="!busy && sessionId && (report || error || !pending)"
          style="display: flex; gap: 8px; flex-wrap: wrap; margin-top: 14px"
        >
          <router-link
            class="btn btn-primary"
            :to="{ path: '/chat', query: reportId ? { session: sessionId, report: reportId } : { session: sessionId } }"
          >
            💬 在智能问答中继续
          </router-link>
          <router-link v-if="reportId" class="btn" :to="`/reports/${reportId}`">
            📊 查看报告详情
          </router-link>
        </div>
      </template>
    </section>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'

import { useAgentStream } from '../composables/useAgentStream'
import PlanCard from '../components/PlanCard.vue'
import ReportCard from '../components/ReportCard.vue'
import RoutingBadge from '../components/RoutingBadge.vue'
import { renderMarkdown } from '../utils/markdown'

const stream = useAgentStream()
const confirmRunner = useAgentStream()

const defaultForm = () => ({
  directory: '',
  max_tags: 3,
  strategy: 'smart',
  unmatched_dir: '',
  keep_source: false,
  on_conflict: 'rename',
  auto_confirm: false,
})

const form = reactive(defaultForm())
const formError = ref('')
const error = ref('')
const started = ref(false)
const routing = ref(null)
const plan = ref(null)
const report = ref(null)
const pending = ref(false)
const prompt = ref('')
const answer = ref('')
const progressList = ref([])
const itemProgress = ref('')
const sessionId = ref('')
const reportId = ref('')
const executingPlan = ref(false)
const phase = ref('idle')

const busy = computed(() => stream.streaming.value || confirmRunner.streaming.value)

const renderedAnswer = computed(() => renderMarkdown(answer.value))

const statusText = computed(() => {
  if (busy.value) {
    if (confirmRunner.streaming.value) return '正在确认 / 执行…'
    return itemProgress.value || '正在整理…'
  }
  if (phase.value === 'pending') return '等待确认'
  if (phase.value === 'done') return '已完成'
  if (phase.value === 'cancelled') return '已取消'
  if (phase.value === 'error') return '未完成'
  return '就绪'
})

function pushProgress(ev) {
  progressList.value.push({ stage: ev.stage || 'progress', message: ev.message || '' })
  if (progressList.value.length > 60) progressList.value.shift()
}

function resetResults() {
  error.value = ''
  routing.value = null
  plan.value = null
  report.value = null
  pending.value = false
  prompt.value = ''
  answer.value = ''
  progressList.value = []
  itemProgress.value = ''
  sessionId.value = ''
  reportId.value = ''
  executingPlan.value = false
  phase.value = 'idle'
}

function resetForm() {
  if (busy.value) return
  Object.assign(form, defaultForm())
  formError.value = ''
  started.value = false
  resetResults()
}

async function submit() {
  if (busy.value) return
  const directory = form.directory.trim()
  if (!directory) {
    formError.value = '请填写本地目录路径'
    return
  }
  formError.value = ''
  resetResults()
  started.value = true
  const options = {
    max_tags: Math.max(0, Number(form.max_tags) || 0),
    strategy: form.strategy,
    on_conflict: form.on_conflict,
    keep_source: !!form.keep_source,
  }
  if (form.unmatched_dir.trim()) options.unmatched_dir = form.unmatched_dir.trim()

  await stream.run(
    '/api/v1/organize/stream',
    {
      directory,
      options,
      auto_confirm: !!form.auto_confirm,
      message: `请整理目录 ${directory}`,
    },
    (ev) => {
      switch (ev.type) {
        case 'routing_decision':
          routing.value = ev
          break
        case 'progress':
          pushProgress(ev)
          if (ev.stage === 'error' && ev.message) {
            error.value = ev.message
            phase.value = 'error'
          }
          break
        case 'item':
          itemProgress.value = `已分析 ${ev.index}/${ev.total}：${ev.item?.file || ''}`
          break
        case 'plan':
          plan.value = ev.plan
          break
        case 'interrupt':
          pending.value = true
          prompt.value = ev.prompt || ''
          if (ev.plan) plan.value = ev.plan
          phase.value = 'pending'
          break
        case 'token':
          answer.value += ev.content || ''
          break
        case 'report':
          report.value = ev.report
          reportId.value = ev.report.id || ''
          pending.value = false
          executingPlan.value = false
          phase.value = 'done'
          break
        case 'meta':
          if (ev.session_id) sessionId.value = ev.session_id
          if (ev.pending_confirmation) pending.value = true
          if (ev.report_id) reportId.value = ev.report_id
          break
        case 'error':
          error.value = ev.message || '整理失败'
          phase.value = 'error'
          break
        case 'done':
          if (ev.session_id) sessionId.value = ev.session_id
          break
        default:
          break
      }
    }
  )
  if (stream.error.value) {
    error.value = stream.error.value
    phase.value = 'error'
  }
  pending.value = pending.value && !report.value && !error.value
  if (pending.value) phase.value = 'pending'
  else if (report.value) phase.value = 'done'
  else if (error.value) phase.value = 'error'
  else if (!busy.value && phase.value !== 'cancelled') phase.value = 'done'
  if (!report.value) executingPlan.value = false
}

async function confirmPlan(action) {
  if (busy.value || !sessionId.value) return
  pending.value = false
  error.value = ''
  executingPlan.value = action === 'confirm'
  phase.value = action === 'confirm' ? 'executing' : 'cancelling'
  progressList.value.push({
    stage: action === 'confirm' ? 'confirm' : 'cancel',
    message: action === 'confirm' ? '已确认整理计划，开始执行文件操作…' : '已取消整理计划…',
  })

  await confirmRunner.run(
    '/api/v1/chat/confirm',
    { session_id: sessionId.value, action },
    (ev) => {
      switch (ev.type) {
        case 'progress':
          pushProgress(ev)
          break
        case 'item_result':
          itemProgress.value = `已处理 ${ev.index}/${ev.total}：${ev.file || ''}`
          break
        case 'token':
          answer.value += ev.content || ''
          break
        case 'report':
          report.value = ev.report
          reportId.value = ev.report.id || ''
          executingPlan.value = false
          phase.value = 'done'
          break
        case 'meta':
          if (ev.report_id) reportId.value = ev.report_id
          break
        case 'error':
          error.value = ev.message || '操作失败'
          phase.value = 'error'
          break
        case 'done':
          phase.value = action === 'confirm' ? 'done' : 'cancelled'
          break
        default:
          break
      }
    }
  )
  if (confirmRunner.error.value) {
    error.value = confirmRunner.error.value
    phase.value = 'error'
  }
  executingPlan.value = false
  if (action === 'cancel' && !error.value) phase.value = 'cancelled'
}
</script>
