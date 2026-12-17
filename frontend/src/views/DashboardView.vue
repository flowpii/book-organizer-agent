<template>
  <div>
    <section class="ai-banner">
      <div class="banner-main">
        <div class="banner-badge">🤖 多 Agent 协作 · LangGraph 编排</div>
        <h1>让豆瓣为你的本地书库自动分类</h1>
        <p>
          扫描本地目录里的电子书，结合豆瓣读书标签确定分类：在根目录下创建类别目录，
          单分类移动到对应目录，多标签则复制到每个类别目录。执行前生成计划等待确认，执行后产出报告并支持继续问答。
        </p>
        <div class="banner-actions">
          <router-link class="btn btn-light btn-lg" to="/organize">📂 开始整理目录</router-link>
          <router-link class="btn btn-outline-light btn-lg" to="/chat">💬 智能问答</router-link>
        </div>
      </div>
      <div class="banner-art">
        <div class="art-tile">📚</div>
        <div class="art-tile">🔖</div>
        <div class="art-tile">🗂</div>
        <div class="art-tile">✨</div>
      </div>
    </section>

    <section class="feature-grid">
      <div class="feature-card" @click="$router.push('/organize')">
        <div class="feature-icon">🔎</div>
        <h3>豆瓣标签分类</h3>
        <p>解析文件名 / ISBN 到豆瓣匹配图书，智能筛选分类标签并过滤噪声标签。</p>
      </div>
      <div class="feature-card" @click="$router.push('/guide')">
        <div class="feature-icon">🗂</div>
        <h3>多标签自动复制</h3>
        <p>单分类移动，多标签复制到每个类别目录后删除源文件，可选保留源文件。</p>
      </div>
      <div class="feature-card" @click="$router.push('/chat')">
        <div class="feature-icon">🛡</div>
        <h3>执行前人工确认</h3>
        <p>先给出逐本整理计划与目标路径，确认后才改动文件；取消不会修改任何文件。</p>
      </div>
      <div class="feature-card" @click="$router.push('/reports')">
        <div class="feature-icon">📊</div>
        <h3>报告与智能问答</h3>
        <p>每次整理生成完整报告，可继续追问分类原因、未匹配明细与历史记录。</p>
      </div>
    </section>

    <div v-if="error" class="form-error" style="margin-bottom: 14px">
      {{ error }}
      <button class="btn btn-sm" style="margin-left: 8px" @click="load">重试</button>
    </div>

    <section class="stats-grid">
      <div class="stat-card">
        <div class="stat-label">整理报告</div>
        <div class="stat-value">{{ stats.reports ?? '—' }}</div>
        <div class="stat-sub">历史执行记录</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">处理图书</div>
        <div class="stat-value">{{ stats.books_total ?? '—' }}</div>
        <div class="stat-sub">累计扫描的电子书</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">已分类</div>
        <div class="stat-value">{{ stats.classified ?? '—' }}</div>
        <div class="stat-sub">未匹配 {{ stats.unmatched ?? 0 }} · 失败 {{ stats.errors ?? 0 }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">移动 / 复制</div>
        <div class="stat-value">{{ stats.moved ?? 0 }} / {{ stats.copied ?? 0 }}</div>
        <div class="stat-sub">去重 {{ stats.deduplicated ?? 0 }} · 跳过 {{ stats.skipped ?? 0 }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">分类目录</div>
        <div class="stat-value">{{ stats.category_count ?? '—' }}</div>
        <div class="stat-sub">{{ (stats.categories || []).slice(0, 4).join('、') || '暂无' }}</div>
      </div>
    </section>

    <div class="grid-2">
      <section class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">最近整理报告</h3>
            <div class="card-sub">点击查看逐本明细与分类说明</div>
          </div>
          <router-link class="btn btn-sm" to="/reports">全部报告</router-link>
        </div>
        <div v-if="loading" class="empty-state"><span class="spinner"></span> 正在加载…</div>
        <div v-else-if="!(stats.recent_reports || []).length" class="empty-state">
          <div class="empty-icon">📭</div>
          <div>还没有整理报告</div>
          <div>先到「目录整理」或「智能问答」整理一个本地图书目录吧。</div>
          <div style="margin-top: 10px">
            <router-link class="btn btn-primary btn-sm" to="/organize">开始整理</router-link>
          </div>
        </div>
        <div v-else>
          <div v-for="rep in stats.recent_reports" :key="rep.id" class="list-item">
            <div style="min-width: 0">
              <div class="list-title">{{ rep.directory || '（未知目录）' }}</div>
              <div class="list-meta">
                <span class="report-id">{{ rep.id }}</span>
                <span>{{ formatTime(rep.created_at) }}</span>
                <span class="chip chip-blue">共 {{ rep.summary?.total ?? 0 }} 本</span>
                <span class="chip chip-green">移动 {{ rep.summary?.moved ?? 0 }}</span>
                <span class="chip chip-blue">复制 {{ rep.summary?.copied ?? 0 }}</span>
                <span v-if="rep.summary?.unmatched" class="chip chip-amber">
                  未匹配 {{ rep.summary.unmatched }}
                </span>
                <span v-if="rep.summary?.errors" class="chip chip-red">
                  失败 {{ rep.summary.errors }}
                </span>
              </div>
            </div>
            <router-link class="list-link" :to="`/reports/${rep.id}`">查看 →</router-link>
          </div>
        </div>
      </section>

      <div style="display: grid; gap: 18px">
        <section class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">Agent 与 MCP 工具</h3>
              <div class="card-sub">编排器按意图自动路由，工具通过 MCP 协议调用</div>
            </div>
          </div>
          <div v-for="agent in agents" :key="agent.type" class="list-item">
            <div>
              <div class="list-title">{{ agent.display_name }}</div>
              <div class="list-meta">{{ agent.description }}</div>
            </div>
            <span class="chip chip-blue">{{ agent.type }}</span>
          </div>
          <div style="height: 10px"></div>
          <div v-for="server in mcpServers" :key="server.name" class="list-item">
            <div>
              <div class="list-title">MCP · {{ server.name }}</div>
              <div class="list-meta">{{ server.description }}</div>
              <div class="list-meta" style="margin-top: 6px">
                <span v-for="tool in server.tools || []" :key="tool.name" class="chip">
                  {{ tool.name }}
                </span>
              </div>
            </div>
            <span class="chip chip-green">{{ (server.tools || []).length }} 个工具</span>
          </div>
        </section>

        <section class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">最近会话</h3>
              <div class="card-sub">继续之前的整理或问答</div>
            </div>
            <router-link class="btn btn-sm" to="/history">历史会话</router-link>
          </div>
          <div v-if="!(sessions || []).length" class="empty-state">还没有会话记录。</div>
          <div v-for="s in sessions" :key="s.id" class="list-item">
            <div style="min-width: 0">
              <div class="list-title">{{ s.title || '新会话' }}</div>
              <div class="list-meta">
                <span>{{ formatTime(s.updated_at) }}</span>
                <span>{{ s.message_count ?? 0 }} 条消息</span>
                <span v-if="s.last_report_id" class="chip chip-blue">{{ s.last_report_id }}</span>
              </div>
            </div>
            <router-link class="list-link" :to="{ path: '/chat', query: { session: s.id } }">
              打开 →
            </router-link>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'

import { api } from '../api'
import { formatTime } from '../utils/markdown'

const loading = ref(true)
const error = ref('')
const dashboard = ref(null)
const sessions = ref([])

const stats = computed(() => dashboard.value?.stats || {})
const agents = computed(() => dashboard.value?.agents || [])
const mcpServers = computed(() => dashboard.value?.mcp_servers || [])

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [dash, sess] = await Promise.all([
      api.dashboard(),
      api.sessions(5).catch(() => ({ sessions: [] })),
    ])
    dashboard.value = dash
    sessions.value = (sess.sessions || []).slice(0, 5)
  } catch (err) {
    error.value = (err && err.message) || '加载仪表盘失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>
